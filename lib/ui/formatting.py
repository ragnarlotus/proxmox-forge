"""Shared human-readable presentation formatting."""


def format_duration(seconds):
    """Format a nonnegative whole number of seconds without changing units."""
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} m {seconds} s"
    if minutes:
        return f"{minutes} m {seconds} s"
    return f"{seconds} s"
