"""Verify the Windows release catalog without rewriting release files."""

from dashboard.package_catalog import PackageIntegrityError, verified_catalog


if __name__ == "__main__":
    try:
        release = verified_catalog()
    except PackageIntegrityError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"Windows package {release['version']} matches its release catalog")
