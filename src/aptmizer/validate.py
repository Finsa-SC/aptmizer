import argparse
import math


def positive_int(value: str) -> int:
    """Accept positive integers only."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid integer value: {value!r}"
        )

    if number < 1:
        raise argparse.ArgumentTypeError(
            "value must be greater than zero"
        )

    return number


def positive_float(value: str) -> float:
    """Accept positive finite floating-point numbers only."""
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid floating-point value: {value!r}"
        )

    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(
            "value must be a positive finite number"
        )

    return number