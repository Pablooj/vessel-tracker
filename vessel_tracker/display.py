from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Set, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from vessel_tracker.config import BBox, Settings
from vessel_tracker.osm_map import Coastline
from vessel_tracker.vessels import Vessel, VesselStore

BLACK = 0
GRAY_30 = 85
GRAY_55 = 170
WHITE = 255
SHIP_LENGTH = 8
STATIC_SPEED_THRESHOLD_KNOTS = 0.5
TOOLTIP_LAYOUT_TIERS_PX = (
    (52, 60, 70, 82),
    (96, 112, 132, 156, 184, 216, 248, 280),
)
TOOLTIP_LAYOUT_ANGLE_STEP = 15
LAND_PREFERENCE_PENALTY = 500
DIRECTION_PREFERENCE_WEIGHT = 45
PORT_NAMES = {
    "ESVGO": "Vigo",
    "VIGO": "Vigo",
    "GBHUL": "Hull",
    "GBLIV": "Liverpool",
    "IEGRN": "Greenore",
    "PTLEI": "Leixoes",
}
SHIP_SHAPE = (
    (0.00, 1.00),
    (0.035, 0.98),
    (0.14, 0.86),
    (0.28, 0.52),
    (0.28, -0.82),
    (-0.28, -0.82),
    (-0.28, 0.52),
    (-0.14, 0.86),
    (-0.035, 0.98),
)

Rectangle = Tuple[int, int, int, int]
Point = Tuple[float, float]


@dataclass(frozen=True)
class Fonts:
    name: ImageFont.FreeTypeFont
    details: ImageFont.FreeTypeFont
    status: ImageFont.FreeTypeFont


@dataclass(frozen=True)
class Tooltip:
    name: str
    details: Tuple[str, str]
    name_bbox: Tuple[int, int, int, int]
    detail_bboxes: Tuple[Tuple[int, int, int, int], Tuple[int, int, int, int]]
    width: int
    height: int


def run_display(
    settings: Settings,
    store: VesselStore,
    coastline: Coastline,
    save_path: str | None = None,
) -> None:
    if save_path:
        image = render_frame(settings, store, coastline)
        image.save(save_path, format="PNG", optimize=True)
        if Path(save_path).stat().st_size >= 2 * 1024 * 1024:
            raise RuntimeError("Rendered PNG exceeds the 2 MB display limit")
        return
    _run_interactive(settings, store, coastline)


def render_frame(settings: Settings, store: VesselStore, coastline: Coastline) -> Image.Image:
    image = Image.new("L", (settings.width, settings.height), WHITE)
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    land_shade = GRAY_55
    mainland = _draw_land(image, coastline, settings.bbox, land_shade)
    _draw_coastline(draw, coastline, settings.bbox, settings.width, settings.height)

    fonts = _load_fonts()
    vessels = store.snapshot(settings.stale_seconds)
    visible = [
        (
            *_map_to_pixel(vessel.lon, vessel.lat, settings.bbox, settings.width, settings.height),
            vessel,
        )
        for vessel in vessels
        if settings.bbox.contains(vessel.lat, vessel.lon)
        and _matches_vessel_types(vessel.ship_type, settings.vessel_types)
    ]
    _draw_markers(draw, visible)

    marker_positions = [(x, y) for x, y, _ in visible]
    crowding = [
        (
            sum(
                math.dist(position, other_position) < 100
                for other_index, other_position in enumerate(marker_positions)
                if other_index != index
            ),
            sum(
                1 / max(math.dist(position, other_position), 1)
                for other_index, other_position in enumerate(marker_positions)
                if other_index != index
            ),
        )
        for index, position in enumerate(marker_positions)
    ]
    placement_order = sorted(
        range(len(visible)),
        key=lambda index: crowding[index],
        reverse=True,
    )
    outer_tier_indices = _outer_tier_label_indices(marker_positions, crowding)
    preferred_angles = [
        _preferred_label_angle(position, marker_positions, settings.width, settings.height)
        for position in marker_positions
    ]
    tooltips = [_make_tooltip(vessel, fonts) for _, _, vessel in visible]
    occupied_boxes: List[Rectangle] = []
    occupied_lines: List[Tuple[Point, Point]] = []
    placed: List[Tuple[Tooltip, Rectangle, Tuple[Point, Point]]] = []
    deferred = []

    for index in placement_order:
        if index in outer_tier_indices:
            deferred.append(index)
            continue
        placement = _place_tooltip(
            tooltips[index],
            marker_positions,
            index,
            mainland,
            settings.width,
            settings.height,
            preferred_angles[index],
            TOOLTIP_LAYOUT_TIERS_PX[0],
            occupied_boxes,
            occupied_lines,
        )
        if placement is None:
            deferred.append(index)
        else:
            placed.append((tooltips[index], placement[0], placement[1]))

    for index in deferred:
        placement = _place_tooltip(
            tooltips[index],
            marker_positions,
            index,
            mainland,
            settings.width,
            settings.height,
            preferred_angles[index],
            TOOLTIP_LAYOUT_TIERS_PX[1],
            occupied_boxes,
            occupied_lines,
        )
        if placement is not None:
            placed.append((tooltips[index], placement[0], placement[1]))

    label_background = GRAY_30 if settings.eink else WHITE
    label_text = WHITE if settings.eink else BLACK
    for _, _, leader in placed:
        draw.line(leader, fill=BLACK, width=1)
    for tooltip, rectangle, _ in placed:
        _draw_tooltip(draw, tooltip, rectangle, fonts, label_background, label_text)

    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _draw_status(
        draw,
        settings.width,
        settings.height,
        fonts.status,
        f"Last updated: {updated}",
        f"{len(visible)} vessels · {len(placed)} labels",
        label_background,
        label_text,
    )
    return image


def _run_interactive(settings: Settings, store: VesselStore, coastline: Coastline) -> None:
    import tkinter as tk
    from PIL import ImageTk

    root = tk.Tk()
    root.title("Vessel tracker")
    image_widget = tk.Label(root)
    image_widget.pack()

    def refresh() -> None:
        frame = render_frame(settings, store, coastline)
        photo = ImageTk.PhotoImage(frame)
        image_widget.configure(image=photo)
        image_widget.image = photo
        root.after(settings.refresh_ms, refresh)

    refresh()
    root.mainloop()


def _load_fonts() -> Fonts:
    if os.name == "nt":
        font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        regular_candidates = [font_dir / "arial.ttf"]
        bold_candidates = [font_dir / "arialbd.ttf"]
    elif sys.platform == "darwin":
        regular_candidates = [
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path("/Library/Fonts/Arial.ttf"),
        ]
        bold_candidates = [
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
            Path("/Library/Fonts/Arial Bold.ttf"),
        ]
    else:
        regular_candidates = [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
        bold_candidates = [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")]

    regular_path = next((path for path in regular_candidates if path.is_file()), None)
    bold_path = next((path for path in bold_candidates if path.is_file()), None)
    if regular_path is None or bold_path is None:
        raise FileNotFoundError("Required regular and bold TrueType fonts were not found")
    return Fonts(
        name=ImageFont.truetype(str(bold_path), 16),
        details=ImageFont.truetype(str(regular_path), 12),
        status=ImageFont.truetype(str(regular_path), 12),
    )


def _map_to_pixel(lon: float, lat: float, bbox: BBox, width: int, height: int) -> Tuple[int, int]:
    x = round((lon - bbox.min_lon) / (bbox.max_lon - bbox.min_lon) * (width - 1))
    y = round((bbox.max_lat - lat) / (bbox.max_lat - bbox.min_lat) * (height - 1))
    return x, y


def _draw_coastline(
    draw: ImageDraw.ImageDraw,
    coastline: Coastline,
    bbox: BBox,
    width: int,
    height: int,
) -> None:
    for line in coastline:
        points = [_map_to_pixel(lon, lat, bbox, width, height) for lon, lat in line]
        if len(points) == 1:
            draw.point(points[0], fill=BLACK)
        elif len(points) > 1:
            draw.line(points, fill=BLACK, width=1)


def _draw_land(image: Image.Image, coastline: Coastline, bbox: BBox, shade: int) -> np.ndarray:
    width, height = image.size
    segments = [
        (x1, y1, x2, y2)
        for line in coastline
        for (x1, y1), (x2, y2) in zip(line, line[1:])
        if y1 != y2
    ]
    longitudes = bbox.min_lon + (np.arange(width) + 0.5) * (
        (bbox.max_lon - bbox.min_lon) / width
    )
    latitudes = bbox.max_lat - (np.arange(height) + 0.5) * (
        (bbox.max_lat - bbox.min_lat) / height
    )
    land = np.zeros((height, width), dtype=bool)
    known_rows = []

    for row, latitude in enumerate(latitudes):
        crossings = []
        for x1, y1, x2, y2 in segments:
            if min(y1, y2) <= latitude < max(y1, y2):
                longitude = x1 + (latitude - y1) * (x2 - x1) / (y2 - y1)
                land_after = y2 < y1
                crossings.append((longitude, land_after))
        if not crossings:
            continue

        known_rows.append(row)
        crossings.sort(key=lambda crossing: crossing[0])
        is_land = not crossings[0][1]
        previous_lon = bbox.min_lon
        for longitude, land_after in crossings:
            end = int(np.searchsorted(longitudes, longitude, side="left"))
            if is_land:
                start = int(np.searchsorted(longitudes, previous_lon, side="left"))
                land[row, start:end] = True
            is_land = land_after
            previous_lon = longitude
        if is_land:
            start = int(np.searchsorted(longitudes, previous_lon, side="left"))
            land[row, start:] = True

    if known_rows:
        known_row_set = set(known_rows)
        for row in range(height):
            if row not in known_row_set:
                nearest = min(known_rows, key=lambda known: abs(known - row))
                land[row] = land[nearest]

    draw = ImageDraw.Draw(image)
    for row in range(height):
        columns = np.flatnonzero(land[row])
        if columns.size == 0:
            continue
        start = previous = int(columns[0])
        for column in columns[1:]:
            column = int(column)
            if column > previous + 1:
                draw.line((start, row, previous, row), fill=shade, width=1)
                start = column
            previous = column
        draw.line((start, row, previous, row), fill=shade, width=1)
    return land


def _largest_land_component(land: np.ndarray) -> np.ndarray:
    visited = np.zeros_like(land, dtype=bool)
    largest_component = np.zeros_like(land, dtype=bool)
    height, width = land.shape
    largest_size = 0

    for row, column in zip(*np.nonzero(land & ~visited)):
        if visited[row, column]:
            continue
        component = []
        stack = [(int(row), int(column))]
        visited[row, column] = True
        while stack:
            current_row, current_column = stack.pop()
            component.append((current_row, current_column))
            for next_row, next_column in (
                (current_row - 1, current_column),
                (current_row + 1, current_column),
                (current_row, current_column - 1),
                (current_row, current_column + 1),
            ):
                if (
                    0 <= next_row < height
                    and 0 <= next_column < width
                    and land[next_row, next_column]
                    and not visited[next_row, next_column]
                ):
                    visited[next_row, next_column] = True
                    stack.append((next_row, next_column))
        if len(component) > largest_size:
            largest_size = len(component)
            largest_component.fill(False)
            rows, columns = zip(*component)
            largest_component[rows, columns] = True
    return largest_component


def _matches_vessel_types(ship_type: str | None, selected_types: List[str]) -> bool:
    if not selected_types:
        return True
    if ship_type is None:
        return False

    normalized_type = ship_type.strip().lower().replace(" ", "_").replace("-", "_")
    try:
        code = int(normalized_type)
    except ValueError:
        return normalized_type in selected_types

    if code == 30:
        category = "fishing"
    elif 31 <= code <= 32 or code == 52:
        category = "tug"
    elif code == 35:
        category = "military"
    elif 33 <= code <= 34:
        category = "other"
    elif code == 36:
        category = "sailing"
    elif code == 37:
        category = "pleasure"
    elif 40 <= code <= 49:
        category = "high_speed_craft"
    elif code == 50:
        category = "pilot"
    elif code == 51:
        category = "search_and_rescue"
    elif 60 <= code <= 69:
        category = "passenger"
    elif 70 <= code <= 79:
        category = "cargo"
    elif 90 <= code <= 99:
        category = "other"
    else:
        return False
    return category in selected_types


def _vessel_category(ship_type: str | None) -> str:
    if ship_type is None:
        return "Unknown type"
    normalized_type = ship_type.strip().lower().replace(" ", "_").replace("-", "_")
    try:
        code = int(normalized_type)
    except ValueError:
        return normalized_type.replace("_", " ").title()
    if 70 <= code <= 79:
        return "Cargo"
    return "Type " + str(code)


def _port_name(destination: str | None) -> str:
    if not destination:
        return "Unknown"
    normalized = "".join(character for character in destination.upper() if character.isalnum())
    return PORT_NAMES.get(normalized, destination.strip())


def _make_tooltip(vessel: Vessel, fonts: Fonts) -> Tooltip:
    name = vessel.name or f"MMSI {vessel.mmsi}"
    speed = f"{vessel.sog:g} kn" if vessel.sog is not None else "Speed unknown"
    details = (
        f"{_vessel_category(vessel.ship_type)} · {speed}",
        f"To: {_port_name(vessel.destination)}",
    )
    name_bbox = fonts.name.getbbox(name)
    detail_bboxes = tuple(fonts.details.getbbox(line) for line in details)
    widths = [name_bbox[2] - name_bbox[0]]
    widths.extend(box[2] - box[0] for box in detail_bboxes)
    heights = [name_bbox[3] - name_bbox[1]]
    heights.extend(box[3] - box[1] for box in detail_bboxes)
    padding = 6
    line_gap = 2
    return Tooltip(
        name=name,
        details=details,
        name_bbox=name_bbox,
        detail_bboxes=detail_bboxes,
        width=max(widths) + padding * 2,
        height=sum(heights) + line_gap * 2 + padding * 2,
    )


def _draw_tooltip(
    draw: ImageDraw.ImageDraw,
    tooltip: Tooltip,
    rectangle: Rectangle,
    fonts: Fonts,
    background: int,
    text_color: int,
) -> None:
    left, top, right, bottom = rectangle
    draw.rounded_rectangle(
        (left, top, right - 1, bottom - 1),
        radius=4,
        fill=background,
        outline=BLACK,
        width=1,
    )
    center_x = left + (right - left) // 2
    y = top + 6
    _draw_centered_text(
        draw,
        tooltip.name,
        fonts.name,
        tooltip.name_bbox,
        center_x,
        y,
        text_color,
    )
    y += tooltip.name_bbox[3] - tooltip.name_bbox[1] + 2
    for text, bbox in zip(tooltip.details, tooltip.detail_bboxes):
        _draw_centered_text(draw, text, fonts.details, bbox, center_x, y, text_color)
        y += bbox[3] - bbox[1] + 2


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    bbox: Tuple[int, int, int, int],
    center_x: int,
    top: int,
    color: int,
) -> None:
    text_width = bbox[2] - bbox[0]
    left = center_x - text_width // 2
    draw.text((left - bbox[0], top - bbox[1]), text, font=font, fill=color)


def _place_tooltip(
    tooltip: Tooltip,
    marker_positions: List[Tuple[int, int]],
    marker_index: int,
    mainland: np.ndarray,
    width: int,
    height: int,
    preferred_angle: float,
    radii: Tuple[int, ...],
    occupied_boxes: List[Rectangle],
    occupied_lines: List[Tuple[Point, Point]],
) -> Tuple[Rectangle, Tuple[Point, Point]] | None:
    marker_x, marker_y = marker_positions[marker_index]
    candidates = []
    for radius in radii:
        for angle in range(0, 360, TOOLTIP_LAYOUT_ANGLE_STEP):
            radians = math.radians(angle)
            center_x = marker_x + radius * math.cos(radians)
            center_y = marker_y + radius * math.sin(radians)
            rectangle = _rectangle_at_center(center_x, center_y, tooltip.width, tooltip.height)
            collision_rectangle = _expand_rectangle(rectangle, 1.08, 1.15)
            angle_difference = abs((angle - preferred_angle + 180) % 360 - 180)
            direction_penalty = DIRECTION_PREFERENCE_WEIGHT * (
                1 - math.cos(math.radians(angle_difference))
            )
            land_fraction = _land_fraction_in_bbox(collision_rectangle, mainland)
            land_penalty = LAND_PREFERENCE_PENALTY * (1 - land_fraction)
            candidates.append(
                (
                    radius + direction_penalty + land_penalty,
                    radius,
                    rectangle,
                    collision_rectangle,
                )
            )
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1]))

    for _, _, rectangle, collision_rectangle in candidates:
        left, top, right, bottom = collision_rectangle
        if left < 0 or top < 0 or right > width or bottom > height:
            continue
        center = (
            round((rectangle[0] + rectangle[2] - 1) / 2),
            round((rectangle[1] + rectangle[3] - 1) / 2),
        )
        leader = ((float(marker_x), float(marker_y)), center)
        collisions = sum(_rectangles_overlap(collision_rectangle, box) for box in occupied_boxes)
        collisions += sum(
            _segment_intersects_bbox(*leader, box)
            for box in occupied_boxes
        )
        collisions += sum(
            _segment_intersects_bbox(*line, collision_rectangle)
            for line in occupied_lines
        )
        collisions += sum(_segments_intersect(*leader, *line) for line in occupied_lines)
        collisions += sum(
            left <= x < right and top <= y < bottom
            for x, y in marker_positions
        )
        if collisions == 0:
            occupied_boxes.append(collision_rectangle)
            occupied_lines.append(leader)
            return rectangle, leader
    return None


def _rectangle_at_center(center_x: float, center_y: float, width: int, height: int) -> Rectangle:
    left = round(center_x - width / 2)
    top = round(center_y - height / 2)
    return left, top, left + width, top + height


def _expand_rectangle(rectangle: Rectangle, width_factor: float, height_factor: float) -> Rectangle:
    left, top, right, bottom = rectangle
    horizontal_padding = math.ceil((right - left) * (width_factor - 1) / 2)
    vertical_padding = math.ceil((bottom - top) * (height_factor - 1) / 2)
    return (
        left - horizontal_padding,
        top - vertical_padding,
        right + horizontal_padding,
        bottom + vertical_padding,
    )


def _rectangles_overlap(first: Rectangle, second: Rectangle) -> bool:
    return (
        first[0] < second[2]
        and first[2] > second[0]
        and first[1] < second[3]
        and first[3] > second[1]
    )


def _land_fraction_in_bbox(rectangle: Rectangle, mainland: np.ndarray) -> float:
    left, top, right, bottom = rectangle
    sample_columns = np.linspace(left, right - 1, num=7).astype(int)
    sample_rows = np.linspace(top, bottom - 1, num=5).astype(int)
    columns = sample_columns[(sample_columns >= 0) & (sample_columns < mainland.shape[1])]
    rows = sample_rows[(sample_rows >= 0) & (sample_rows < mainland.shape[0])]
    if columns.size == 0 or rows.size == 0:
        return 0.0
    sampled_land = mainland[np.ix_(rows, columns)]
    return float(np.count_nonzero(sampled_land)) / sampled_land.size


def _preferred_label_angle(
    position: Tuple[int, int],
    marker_positions: List[Tuple[int, int]],
    width: int,
    height: int,
) -> float:
    x, y = position
    direction_x = 0.0
    direction_y = 0.0
    for other_x, other_y in marker_positions:
        delta_x = x - other_x
        delta_y = y - other_y
        distance = math.hypot(delta_x, delta_y)
        if 0 < distance < 180:
            weight = 1 / distance
            direction_x += delta_x * weight
            direction_y += delta_y * weight

    if math.hypot(direction_x, direction_y) < 1e-6:
        direction_x = x - width / 2
        direction_y = y - height / 2
    return math.degrees(math.atan2(direction_y, direction_x))


def _outer_tier_label_indices(
    marker_positions: List[Tuple[int, int]],
    crowding: List[Tuple[int, float]],
) -> Set[int]:
    remaining = set(range(len(marker_positions)))
    outer_tier_indices = set()
    while remaining:
        component = []
        frontier = [remaining.pop()]
        while frontier:
            index = frontier.pop()
            component.append(index)
            neighbors = [
                other_index
                for other_index in remaining
                if math.dist(marker_positions[index], marker_positions[other_index]) < 100
            ]
            for other_index in neighbors:
                remaining.remove(other_index)
                frontier.append(other_index)
        if len(component) >= 4:
            count = max(1, math.ceil(len(component) / 3))
            component.sort(key=lambda index: crowding[index], reverse=True)
            outer_tier_indices.update(component[:count])
    return outer_tier_indices


def _segment_intersects_bbox(start: Point, end: Point, bbox: Rectangle) -> bool:
    x0, y0 = start
    x1, y1 = end
    x_min, y_min, x_max, y_max = bbox
    dx, dy = x1 - x0, y1 - y0
    lower, upper = 0.0, 1.0
    for p, q in (
        (-dx, x0 - x_min),
        (dx, x_max - x0),
        (-dy, y0 - y_min),
        (dy, y_max - y0),
    ):
        if p == 0:
            if q < 0:
                return False
            continue
        ratio = q / p
        if p < 0:
            lower = max(lower, ratio)
        else:
            upper = min(upper, ratio)
        if lower > upper:
            return False
    return True


def _segments_intersect(
    start_a: Point,
    end_a: Point,
    start_b: Point,
    end_b: Point,
) -> bool:
    def orientation(a: Point, b: Point, c: Point) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    first = orientation(start_a, end_a, start_b)
    second = orientation(start_a, end_a, end_b)
    third = orientation(start_b, end_b, start_a)
    fourth = orientation(start_b, end_b, end_a)
    if first * second < 0 and third * fourth < 0:
        return True

    def on_segment(a: Point, b: Point, point: Point) -> bool:
        return (
            min(a[0], b[0]) <= point[0] <= max(a[0], b[0])
            and min(a[1], b[1]) <= point[1] <= max(a[1], b[1])
        )

    return (
        (first == 0 and on_segment(start_a, end_a, start_b))
        or (second == 0 and on_segment(start_a, end_a, end_b))
        or (third == 0 and on_segment(start_b, end_b, start_a))
        or (fourth == 0 and on_segment(start_b, end_b, end_a))
    )


def _draw_markers(
    draw: ImageDraw.ImageDraw,
    visible: List[Tuple[int, int, Vessel]],
) -> None:
    for x, y, vessel in visible:
        if vessel.sog is not None and 0 <= vessel.sog <= STATIC_SPEED_THRESHOLD_KNOTS:
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=WHITE, outline=BLACK, width=1)
            draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill=BLACK)
            continue
        radians = math.radians(vessel.course)
        cosine = math.cos(radians)
        sine = math.sin(radians)
        points = []
        for shape_x, shape_y in SHIP_SHAPE:
            offset_x = shape_x * SHIP_LENGTH
            offset_y = shape_y * SHIP_LENGTH
            points.append(
                (
                    round(x + offset_x * cosine + offset_y * sine),
                    round(y + offset_x * sine - offset_y * cosine),
                )
            )
        draw.polygon(points, fill=BLACK)


def _draw_status(
    draw: ImageDraw.ImageDraw,
    width: int,
    height: int,
    font: ImageFont.FreeTypeFont,
    updated: str,
    status: str,
    background: int,
    label_text: int,
) -> None:
    padding = 5
    bbox = font.getbbox(updated)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]
    left, top = 6, 6
    right, bottom = left + text_width + padding * 2, top + text_height + padding * 2
    draw.rounded_rectangle(
        (left, top, right - 1, bottom - 1),
        radius=4,
        fill=background,
        outline=BLACK,
        width=1,
    )
    draw.text(
        (left + padding - bbox[0], top + padding - bbox[1]),
        updated,
        font=font,
        fill=label_text,
    )

    status_bbox = font.getbbox(status)
    status_height = status_bbox[3] - status_bbox[1]
    draw.text(
        (6 - status_bbox[0], height - 6 - status_height - status_bbox[1]),
        status,
        font=font,
        fill=BLACK,
    )
