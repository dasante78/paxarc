import json

import pytest

from paxarc.signals import Signal, SignalSchema


def test_projection_is_explicit_and_independent():
    schema = SignalSchema(
        (
            Signal("verified", "bool"),
            Signal("attempts", "int", ("local", "log")),
            Signal("score", "float", ("remote",)),
            Signal("tier", "str", ("local", "remote")),
        )
    )
    values = {"verified": False, "attempts": 0, "score": 0.1, "tier": "basic"}
    copy = schema.validate(values)
    assert copy == values and copy is not values
    assert schema.project(values, "local") == {
        "verified": False,
        "attempts": 0,
        "tier": "basic",
    }
    assert schema.project(values, "log") == {"attempts": 0}
    assert schema.project(values, "remote") == {"score": 0.1, "tier": "basic"}
    assert schema.project({"verified": True}, "remote") == {}
    assert schema.validate({}) == {}
    assert SignalSchema().project({}, "log") == {}
    with pytest.raises(ValueError):
        schema.project({}, "all")
    with pytest.raises(ValueError):
        schema.project({"verified": "yes"}, "remote")
    assert schema == SignalSchema.from_dict(json.loads(json.dumps(schema.to_dict())))


def test_config_copy_and_default():
    config = [
        {"name": "score", "kind": "float"},
        {"name": "ok", "kind": "bool", "destinations": ["log"]},
    ]
    schema = SignalSchema.from_dict(config)
    config[1]["destinations"].append("remote")
    schema.to_dict()[1]["destinations"].append("remote")
    assert schema.fields == (Signal("score", "float"), Signal("ok", "bool", ("log",)))


@pytest.mark.parametrize(
    "row",
    [
        {},
        None,
        {"kind": "bool"},
        {"name": "ok"},
        {"name": "ok", "kind": "expression"},
        {"name": "ok", "kind": "str", "script": "print(1)"},
        *(
            {"name": "ok", "kind": "str", "destinations": d}
            for d in [[], None, "log", ["*"], ["log", "log"], [{}]]
        ),
    ],
)
def test_malformed_config(row):
    with pytest.raises(ValueError):
        SignalSchema.from_dict([row])


@pytest.mark.parametrize(
    "name",
    [
        "requests",
        "failures",
        "status",
        "sensitive",
        "window",
        "actor",
        "route",
        "reason",
        "action",
        "timestamp",
        "retry",
        "password",
        "api_key",
        "cookie",
        "authorization",
        "session_id",
        "client_secret",
        "access_token",
        "jwt",
        "private_key",
        "pwd",
        "",
        "a.b",
        "a\n",
        "x" * 65,
        None,
    ],
)
def test_invalid_names(name):
    with pytest.raises(ValueError):
        Signal(name, "str")


@pytest.mark.parametrize(
    "kind,value",
    [
        ("int", True),
        ("int", 2**53),
        ("int", -(2**53)),
        ("int", 1.0),
        ("bool", 0),
        ("float", 1),
        ("float", float("nan")),
        ("float", float("inf")),
        ("str", "x" * 129),
        ("str", "x\n"),
        ("str", []),
        ("str", None),
    ],
)
def test_strict_values(kind, value):
    with pytest.raises(ValueError):
        SignalSchema((Signal("field", kind),)).validate({"field": value})


def test_unknown_keys_and_errors_never_echo_input():
    schema = SignalSchema((Signal("count", "int"),))
    for data in [{"private": 1}, {"count": "private"}, ["private"], {1: "private"}]:
        with pytest.raises(ValueError) as error:
            schema.validate(data)
        assert "private" not in str(error.value)


def test_schema_limits():
    fields = tuple(Signal(f"field_{i}", "str") for i in range(32))
    assert SignalSchema(fields).validate({"field_0": "a" * 128})
    for invalid in [
        (fields[0], fields[0]),
        fields + (Signal("extra", "bool"),),
        [],
        (1,),
    ]:
        with pytest.raises(ValueError):
            SignalSchema(invalid)
