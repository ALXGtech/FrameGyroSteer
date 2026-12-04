import json
import math


def valid_rotation(values):
    if len(values) != 9 or not all(math.isfinite(v) for v in values):
        return False
    rows = [values[i:i + 3] for i in (0, 3, 6)]
    for i in range(3):
        for j in range(3):
            dot = sum(rows[i][k] * rows[j][k] for k in range(3))
            if abs(dot - (1.0 if i == j else 0.0)) > 0.02:
                return False
    a, b, c = rows
    det = (a[0] * (b[1] * c[2] - b[2] * c[1])
           - a[1] * (b[0] * c[2] - b[2] * c[0])
           + a[2] * (b[0] * c[1] - b[1] * c[0]))
    return abs(det - 1.0) <= 0.02


def web_update(text, paths):
    try:
        message = json.loads(text)
    except ValueError:
        return None
    if (not isinstance(message, dict) or message.get("type") != "update_component_states"
            or message.get("device") not in paths
            or not isinstance(message.get("components"), dict)):
        return None
    return {"kind": "web_input", "device": message["device"],
            "components": message["components"]}
