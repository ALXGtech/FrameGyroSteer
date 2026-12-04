import axis_probe as axis


def steer_packet(value):
    if type(value) is not int or not -32767 <= value <= 32767:
        raise ValueError("Steering output must be a signed normalized integer")
    return axis.EVENT.pack(0, 0, 3, 0, value) + axis.EVENT.pack(0, 0, 0, 0, 0)
