"""
Authentication API endpoints for the React frontend.

Endpoints:
  POST /api/auth/login/ — Check password and start verification when enabled
  POST /api/auth/verify-login/ — Verify an email code and issue a token
  POST /api/auth/logout/ — Logout (invalidate session)
  GET  /api/auth/user/ — Get current user info
"""

import json
import re
from datetime import datetime, timedelta, timezone as utc_timezone
from secrets import compare_digest, randbelow
from smtplib import SMTPException
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.sessions.models import Session
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.authentication import TokenAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .dashboard_mail import send_dashboard_email

CODE_LIFETIME = timedelta(minutes=5)
CODE_RESEND_INTERVAL = timedelta(seconds=60)
CODE_SEND_WINDOW = timedelta(minutes=15)
CODE_MAX_SENDS = 3
CODE_MAX_ATTEMPTS = 5
CODE_CHALLENGE_SALT = "endpoint-sentinel.dashboard-email-challenge"


def _has_account(user, account_type):
    if account_type == "company":
        return bool(getattr(user, "company_admin", None) or getattr(user, "employee", None))
    return account_type == "individual" and bool(getattr(user, "individual_account", None))


def _object_body(request):
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _login_response(user, account_type):
    token, _ = Token.objects.get_or_create(user=user)

    if account_type == "company":
      company = getattr(getattr(user, "company_admin", None), "name", None)
      if not company:
        company = getattr(getattr(user, "employee", None), "company", None)
        company = getattr(company, "name", None)
      account_name = company or user.get_full_name() or user.username
    else:
      individual = getattr(user, "individual_account", None)
      account_name = (
        getattr(individual, "organization_name", "")
        or user.get_full_name()
        or user.username
      )

    return JsonResponse({
        "user_id": user.id,
        "username": user.username,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "account_type": account_type,
        "account_name": account_name,
        "token": token.key
    })


def _code_digest(challenge_id, code):
    return salted_hmac("endpoint-sentinel.dashboard-email-code", f"{challenge_id}:{code}", algorithm="sha256").hexdigest()


def _challenge_key(user_id):
    # Django generates 32-character browser session keys. This deterministic
    # 40-character key is server-only and never contains authenticated session data.
    key = salted_hmac("endpoint-sentinel.dashboard-email-state", str(user_id), algorithm="sha256").hexdigest()
    return key[:40]


def _read_challenge(user_id):
    session = Session.objects.filter(session_key=_challenge_key(user_id), expire_date__gt=timezone.now()).first()
    return session.get_decoded() if session else {}


def _save_challenge(user_id, state):
    # Callers hold the user row lock so resets, attempts, and consumption serialize.
    expires = datetime.fromtimestamp(max(state["expires_at"], state["window_ends_at"]), tz=utc_timezone.utc)
    Session.objects.update_or_create(session_key=_challenge_key(user_id), defaults={
        "session_data": Session.objects.encode(state),
        "expire_date": expires,
    })


def _issue_email_code(user, account_type):
    recipient = settings.DASHBOARD_EMAIL_CODE_RECIPIENT
    if not recipient or not settings.DEFAULT_FROM_EMAIL:
        return JsonResponse({"error": "Sign-in email delivery is unavailable."}, status=503)

    nonce = uuid4().hex
    code = f"{randbelow(1_000_000):06d}"
    with transaction.atomic():
        locked_user = get_user_model().objects.select_for_update().get(pk=user.pk)
        password_proof = locked_user.get_session_auth_hash()
        if not locked_user.is_active or not compare_digest(password_proof, user.get_session_auth_hash()):
            return JsonResponse({"error": "Invalid credentials"}, status=401)
        at = timezone.now().timestamp()
        previous = _read_challenge(user.pk)
        same_window = bool(previous and at < previous["window_ends_at"])
        if previous and (at - previous["issued_at"] < CODE_RESEND_INTERVAL.total_seconds() or
                         (same_window and previous["sends_in_window"] >= CODE_MAX_SENDS)):
            return JsonResponse({"error": "Too many sign-in codes requested. Wait before trying again."}, status=429)
        _save_challenge(user.pk, {
            "nonce": nonce,
            "account_type": account_type,
            "code_digest": _code_digest(nonce, code),
            "password_proof": password_proof,
            "expires_at": at + CODE_LIFETIME.total_seconds(),
            "issued_at": at,
            "window_ends_at": previous["window_ends_at"] if same_window else at + CODE_SEND_WINDOW.total_seconds(),
            "sends_in_window": previous["sends_in_window"] + 1 if same_window else 1,
            "failed_attempts": 0,
        })

    try:
        delivered = send_dashboard_email(
            "VP-INFRA dashboard sign-in code",
            f"A dashboard sign-in was requested for {user.get_username()}.\n\n"
            f"Verification code: {code}\n\n"
            "The code expires in five minutes. Use it only for a sign-in you initiated.",
        )
    except (OSError, SMTPException, ValidationError, ValueError):
        delivered = 0
    if delivered != 1:
        with transaction.atomic():
            if get_user_model().objects.select_for_update().filter(pk=user.pk).exists():
                state = _read_challenge(user.pk)
                if state.get("nonce") == nonce:
                    state["code_digest"] = ""
                    state["password_proof"] = ""
                    _save_challenge(user.pk, state)
        return JsonResponse({"error": "Sign-in email delivery is unavailable."}, status=503)

    challenge_id = signing.dumps([str(user.pk), nonce], salt=CODE_CHALLENGE_SALT)
    return JsonResponse({"verification_required": True, "challenge_id": challenge_id}, status=202)


@never_cache
@csrf_exempt
@require_POST
def login(request):
    data = _object_body(request)
    username = data.get("username", "")
    password = data.get("password", "")
    account_type = data.get("account_type", "individual")
    if not isinstance(username, str) or not isinstance(password, str) or not username.strip() or not password.strip():
        return JsonResponse({"error": "username and password required"}, status=400)
    if not isinstance(account_type, str) or account_type.strip() not in ("company", "individual"):
        return JsonResponse({"error": "Invalid credentials"}, status=401)

    account_type = account_type.strip()
    user = authenticate(request, username=username.strip(), password=password.strip())
    if user is None or not _has_account(user, account_type):
        return JsonResponse({"error": "Invalid credentials"}, status=401)
    if settings.DASHBOARD_EMAIL_CODE_ENABLED:
        return _issue_email_code(user, account_type)
    return _login_response(user, account_type)


@never_cache
@csrf_exempt
@require_POST
def verify_login(request):
    if not settings.DASHBOARD_EMAIL_CODE_ENABLED:
        return JsonResponse({"error": "Email sign-in verification is unavailable."}, status=404)

    data = _object_body(request)
    code = data.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        return JsonResponse({"error": "Enter a six-digit verification code."}, status=400)
    invalid = {"error": "Invalid or expired verification code."}
    challenge_id = data.get("challenge_id")
    if not isinstance(challenge_id, str) or len(challenge_id) > 512:
        return JsonResponse(invalid, status=401)
    try:
        user_id, nonce = signing.loads(challenge_id, salt=CODE_CHALLENGE_SALT, max_age=CODE_LIFETIME)
    except (signing.BadSignature, ValueError):
        return JsonResponse(invalid, status=401)

    with transaction.atomic():
        user = get_user_model().objects.select_for_update().filter(pk=user_id, is_active=True).first()
        state = _read_challenge(user_id)
        if (not user or state.get("nonce") != nonce or not state.get("code_digest")
                or state["expires_at"] <= timezone.now().timestamp()
                or state["failed_attempts"] >= CODE_MAX_ATTEMPTS
                or not compare_digest(state["password_proof"], user.get_session_auth_hash())
                or not _has_account(user, state["account_type"])):
            return JsonResponse(invalid, status=401)
        if not compare_digest(state["code_digest"], _code_digest(nonce, code)):
            state["failed_attempts"] += 1
            _save_challenge(user_id, state)
            return JsonResponse(invalid, status=401)

        state["code_digest"] = ""
        state["password_proof"] = ""
        _save_challenge(user_id, state)
        return _login_response(user, state["account_type"])


@api_view(['POST'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def logout(request):
    """
    POST /api/auth/logout/
    
    Logout user by invalidating their token.
    
    Headers:
      Authorization: Token <token>
    
    Response:
      {
        "message": "Logged out successfully"
      }
    """
    # Delete token to logout
    Token.objects.filter(user=request.user).delete()
    
    return Response({"message": "Logged out successfully"})


@api_view(['GET'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def get_user(request):
    """
    GET /api/auth/user/
    
    Get current authenticated user info.
    
    Headers:
      Authorization: Token <token>
    
    Response:
      {
        "user_id": 1,
        "username": "acme_admin",
        "email": "admin@acmecorp.com",
        "first_name": "John",
        "last_name": "Admin",
        "is_staff": false
      }
    """
    user = request.user
    return Response({
        "user_id": user.id,
        "username": user.username,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "is_staff": user.is_staff
    })
