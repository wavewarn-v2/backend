from wavewarn.heatwave.cap_parser import (
    CAPParserError,
    parse_cap_alert,
    parse_cap_feed,
)


SAMPLE_CAP = """<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
    <identifier>TEST-001</identifier>
    <sender>test@example.org</sender>
    <sent>2026-08-10T08:00:00+00:00</sent>
    <status>Actual</status>
    <msgType>Alert</msgType>
    <scope>Public</scope>

    <info>
        <category>Met</category>
        <event>Heat Warning</event>
        <urgency>Immediate</urgency>
        <severity>Severe</severity>
        <certainty>Likely</certainty>
        <effective>2026-08-10T09:00:00+00:00</effective>
        <onset>2026-08-10T10:00:00+00:00</onset>
        <expires>2026-08-11T18:00:00+00:00</expires>
        <headline>Heat Warning</headline>
        <description>Dangerously hot conditions are expected.</description>
        <instruction>Take precautions and stay hydrated.</instruction>

        <area>
            <areaDesc>Test Region</areaDesc>
            <polygon>12.90,77.50 13.00,77.60 12.95,77.70</polygon>
            <circle>12.95,77.60 10</circle>
        </area>
    </info>
</alert>
"""


def test_parse_cap_alert():
    alert = parse_cap_alert(
        SAMPLE_CAP,
        source_url="https://example.org/cap.xml",
    )

    assert alert.identifier == "TEST-001"
    assert alert.sender == "test@example.org"
    assert alert.status == "Actual"
    assert alert.msg_type == "Alert"
    assert alert.scope == "Public"

    assert alert.category == "Met"
    assert alert.event == "Heat Warning"
    assert alert.urgency == "Immediate"
    assert alert.severity == "Severe"
    assert alert.certainty == "Likely"

    assert alert.headline == "Heat Warning"
    assert alert.description == (
        "Dangerously hot conditions are expected."
    )
    assert alert.instruction == (
        "Take precautions and stay hydrated."
    )

    assert alert.source_url == "https://example.org/cap.xml"

    assert len(alert.areas) == 1
    assert alert.areas[0].area_desc == "Test Region"
    assert len(alert.areas[0].polygon) == 1
    assert len(alert.areas[0].circle) == 1


def test_parse_cap_feed_single_alert():
    alerts = parse_cap_feed(SAMPLE_CAP)

    assert len(alerts) == 1
    assert alerts[0].identifier == "TEST-001"


def test_parse_invalid_xml():
    invalid_xml = "<alert>"

    try:
        parse_cap_alert(invalid_xml)
        assert False, "Expected CAPParserError"
    except CAPParserError:
        pass


def test_parse_non_cap_root():
    xml = "<notAnAlert></notAnAlert>"

    try:
        parse_cap_alert(xml)
        assert False, "Expected CAPParserError"
    except CAPParserError:
        pass