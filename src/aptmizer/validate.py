import math, argparse

def positive_float(value: str) -> float:
    """Accept positive floating-point numbers only."""
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid numeric value: {value!r}"
        )

    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(
            "value must be a positive finite number"
        )

    return number
