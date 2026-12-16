"""GPS arithmetic shared by the live view and replay."""
import math


def valid(fix):
    return (fix.status.status >= 0 and math.isfinite(fix.latitude) and math.isfinite(fix.longitude)
            and (fix.latitude, fix.longitude) != (0.0, 0.0))


def metres(lat0, lon0, lat, lon):
    """East and north of the first point. Flat-earth, which is fine over a test field."""
    scale = 111195.0
    return (round((lon - lon0) * scale * math.cos(math.radians(lat0)), 2),
            round((lat - lat0) * scale, 2))
