from datetime import timedelta


ONLINE_AGE = timedelta(seconds=60)
OFFLINE_AGE = timedelta(seconds=120)


def presence_at(last_seen, at):
    if last_seen is None:
        return "offline"
    age = at - last_seen
    if age <= ONLINE_AGE:
        return "online"
    if age <= OFFLINE_AGE:
        return "warning"
    return "offline"
