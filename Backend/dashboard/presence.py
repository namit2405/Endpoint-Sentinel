from datetime import timedelta


ONLINE_AGE = timedelta(minutes=3)


def presence_at(last_seen, at):
    if last_seen is None:
        return "offline"
    age = at - last_seen
    if age <= ONLINE_AGE:
        return "online"
    return "offline"
