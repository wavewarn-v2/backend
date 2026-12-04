from typing import List, Optional
import xml.etree.ElementTree as ET

from .cap_models import CAPAlert, CAPArea


class CAPParserError(ValueError):
    """Raised when CAP content cannot be parsed."""


def _strip_namespace(tag: str) -> str:
    """Return an XML tag without its namespace."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _child_text(
    element: Optional[ET.Element],
    name: str,
) -> Optional[str]:
    """Return the text of the first direct child matching name."""
    if element is None:
        return None

    for child in element:
        if _strip_namespace(child.tag) == name:
            if child.text is None:
                return None
            return child.text.strip()

    return None


def _find_children(
    element: Optional[ET.Element],
    name: str,
) -> List[ET.Element]:
    """Return direct children matching name."""
    if element is None:
        return []

    return [
        child
        for child in element
        if _strip_namespace(child.tag) == name
    ]


def _parse_area(area_element: ET.Element) -> CAPArea:
    """Parse one CAP area element."""
    polygon: List[str] = []
    circle: List[str] = []

    for child in area_element:
        name = _strip_namespace(child.tag)

        if name == "polygon" and child.text:
            polygon.append(child.text.strip())

        elif name == "circle" and child.text:
            circle.append(child.text.strip())

    return CAPArea(
        area_desc=_child_text(area_element, "areaDesc"),
        polygon=polygon,
        circle=circle,
    )


def parse_cap_alert(
    content: str | bytes,
    *,
    source_url: Optional[str] = None,
) -> CAPAlert:
    """
    Parse one CAP XML alert into a normalized CAPAlert.

    This function only parses and normalizes the official CAP alert.
    It does not determine whether the alert represents a heatwave.
    """

    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise CAPParserError("Invalid CAP XML") from exc

    if _strip_namespace(root.tag) != "alert":
        raise CAPParserError(
            f"Expected CAP <alert> root element, got "
            f"<{_strip_namespace(root.tag)}>"
        )

    info_elements = _find_children(root, "info")

    info = info_elements[0] if info_elements else None

    areas: List[CAPArea] = []

    for area_element in _find_children(info, "area"):
        areas.append(_parse_area(area_element))

    return CAPAlert(
        identifier=_child_text(root, "identifier"),
        sender=_child_text(root, "sender"),
        sent=_child_text(root, "sent"),
        status=_child_text(root, "status"),
        msg_type=_child_text(root, "msgType"),
        scope=_child_text(root, "scope"),
        category=_child_text(info, "category"),
        event=_child_text(info, "event"),
        urgency=_child_text(info, "urgency"),
        severity=_child_text(info, "severity"),
        certainty=_child_text(info, "certainty"),
        effective=_child_text(info, "effective"),
        onset=_child_text(info, "onset"),
        expires=_child_text(info, "expires"),
        headline=_child_text(info, "headline"),
        description=_child_text(info, "description"),
        instruction=_child_text(info, "instruction"),
        areas=areas,
        source_url=source_url,
    )


def parse_cap_feed(
    content: str | bytes,
    *,
    source_url: Optional[str] = None,
) -> List[CAPAlert]:
    """
    Parse CAP XML containing one or more <alert> elements.

    Returns normalized CAPAlert objects.
    """

    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise CAPParserError("Invalid CAP XML") from exc

    if _strip_namespace(root.tag) == "alert":
        return [
            parse_cap_alert(
                content,
                source_url=source_url,
            )
        ]

    alerts = [
        element
        for element in root.iter()
        if _strip_namespace(element.tag) == "alert"
    ]

    if not alerts:
        raise CAPParserError("No CAP <alert> elements found")

    return [
        parse_cap_alert(
            ET.tostring(alert, encoding="unicode"),
            source_url=source_url,
        )
        for alert in alerts
    ]