from math import ceil, sqrt


SEAT_LAYOUTS = {
    "STRAIGHT",
    "REVERSE",
    "COLUMN_TOP_DOWN",
    "COLUMN_BOTTOM_UP",
    "ZIGZAG",
    "ZIGZAG_BOTTOM_UP",
    "ROW_ZIGZAG",
    "ROW_ZIGZAG_REVERSE",
}
MAX_SEAT_ROWS = 6

SEAT_LAYOUT_CHOICES = [
    ("STRAIGHT", "Row-wise: left to right, top to bottom"),
    ("REVERSE", "Row-wise: right to left, bottom to top"),
    ("COLUMN_TOP_DOWN", "Column-wise: top to bottom"),
    ("COLUMN_BOTTOM_UP", "Column-wise: bottom to top"),
    ("ZIGZAG", "Column zig-zag: top-down then bottom-up"),
    ("ZIGZAG_BOTTOM_UP", "Column zig-zag: bottom-up then top-down"),
    ("ROW_ZIGZAG", "Row zig-zag: left-to-right then right-to-left"),
    ("ROW_ZIGZAG_REVERSE", "Row zig-zag: bottom-right then upward"),
]


def normalize_seat_layout(layout="STRAIGHT"):
    layout = str(layout).strip().upper()

    if layout not in SEAT_LAYOUTS:
        raise ValueError(
            "Choose a supported seat layout: "
            + ", ".join(value for value, _label in SEAT_LAYOUT_CHOICES)
            + "."
        )

    return layout


def seat_position_order(capacity, layout="STRAIGHT"):
    """Return row-major seat labels in the selected traversal order."""
    try:
        capacity = int(capacity)
    except (TypeError, ValueError) as error:
        raise ValueError("Room capacity must be a non-negative integer.") from error

    if capacity < 0:
        raise ValueError("Room capacity must be a non-negative integer.")

    layout = normalize_seat_layout(layout)

    if capacity <= 0:
        return []

    if layout == "STRAIGHT":
        return list(range(1, capacity + 1))
    if layout == "REVERSE":
        return list(range(capacity, 0, -1))

    rows = min(MAX_SEAT_ROWS, ceil(sqrt(capacity)))
    columns = ceil(capacity / rows)
    ordered = []

    if layout in {"COLUMN_TOP_DOWN", "COLUMN_BOTTOM_UP"}:
        for column in range(columns):
            row_indices = range(rows)
            if layout == "COLUMN_BOTTOM_UP":
                row_indices = range(rows - 1, -1, -1)
            for row in row_indices:
                seat = row * columns + column + 1
                if seat <= capacity:
                    ordered.append(seat)
        return ordered

    if layout in {"ZIGZAG", "ZIGZAG_BOTTOM_UP"}:
        for column in range(columns):
            row_indices = range(rows)
            reverse_rows = column % 2 == 1
            if layout == "ZIGZAG_BOTTOM_UP":
                reverse_rows = not reverse_rows
            if reverse_rows:
                row_indices = range(rows - 1, -1, -1)
            for row in row_indices:
                seat = row * columns + column + 1
                if seat <= capacity:
                    ordered.append(seat)
        return ordered

    row_indices = range(rows)
    if layout == "ROW_ZIGZAG_REVERSE":
        row_indices = range(rows - 1, -1, -1)
    for row in row_indices:
        column_indices = range(columns)
        reverse_columns = row % 2 == 1
        if layout == "ROW_ZIGZAG_REVERSE":
            reverse_columns = not reverse_columns
        if reverse_columns:
            column_indices = range(columns - 1, -1, -1)
        for column in column_indices:
            seat = row * columns + column + 1
            if seat <= capacity:
                ordered.append(seat)

    return ordered
