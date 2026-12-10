"""Tests for _edit_bsp_yaml_value(), which Do CREATE and Do UPDATE use to apply a
domain .conf's compiler, OS and [library_N] param_ settings to the domain's
bsp.yaml before regenerating the BSP."""

from vitis_paths import read_config
from vitis_platform import _edit_bsp_yaml_value


# Lines of the bsp.yaml that Vitis 2024.1 generates for the REVC standalone
# domain, with the xiltimer library's parameters.
BSP_YAML = """\
family: Zynq
config: None
os: standalone
os_config:
  standalone:
    standalone_stdin:
      name: standalone_stdin
      permission: read_write
      type: string
      value: ps7_uart_0
      default: ps7_uart_0
      description: stdin peripheral
lib_config:
  xiltimer:
    XILTIMER_en_interval_timer:
      name: XILTIMER_en_interval_timer
      permission: read_write
      type: boolean
      value: 'false'
      default: 'false'
      description: Enable Interval Timer
    XILTIMER_sleep_timer:
      name: XILTIMER_sleep_timer
      permission: read_write
      type: string
      value: Default
      default: Default
      description: This parameter is used to select specific timer for sleep functionality
    XILTIMER_tick_timer:
      name: XILTIMER_tick_timer
      permission: read_write
      type: string
      value: None
      default: None
      description: This parameter is used to select specific timer for tick functionality
"""


def write_bsp(tmp_path):
    path = tmp_path / "bsp.yaml"
    path.write_text(BSP_YAML)
    return path


def values(path):
    """{parameter: value} for every parameter block in the file."""
    found, name = {}, None
    for line in path.read_text().split("\n"):
        stripped = line.strip()
        if stripped.startswith("name: "):
            name = stripped[len("name: "):]
        elif stripped.startswith("value: ") and name:
            found[name] = stripped[len("value: "):]
            name = None
    return found


def test_a_library_param_from_a_conf_reaches_bsp_yaml(tmp_path):
    # configparser lowercases option names, so the .conf's
    # param_XILTIMER_tick_timer reaches the editor as xiltimer_tick_timer.
    (tmp_path / "domain.conf").write_text(
        "[library_0]\n"
        "name = xiltimer\n"
        "param_XILTIMER_tick_timer = ps7_scutimer_0\n")
    config = read_config(str(tmp_path), "domain")
    (option,) = [o for o in config.options("library_0") if o.startswith("param_")]
    assert option == "param_xiltimer_tick_timer"

    bsp = write_bsp(tmp_path)
    assert _edit_bsp_yaml_value(str(bsp), option[len("param_"):],
                                config.get("library_0", option))

    after = values(bsp)
    assert after["XILTIMER_tick_timer"] == "'ps7_scutimer_0'"
    assert after["XILTIMER_sleep_timer"] == "Default"
    assert after["XILTIMER_en_interval_timer"] == "'false'"
    assert "config: reconfig" in bsp.read_text().split("\n")


def test_only_the_value_line_changes(tmp_path):
    bsp = write_bsp(tmp_path)
    assert _edit_bsp_yaml_value(str(bsp), "XILTIMER_tick_timer", "ps7_scutimer_0")
    changed = [(old, new) for old, new in zip(BSP_YAML.split("\n"), bsp.read_text().split("\n"))
               if old != new]
    assert changed == [
        ("config: None", "config: reconfig"),
        ("      value: None", "      value: 'ps7_scutimer_0'"),
    ]


def test_lowercase_names_still_match(tmp_path):
    bsp = write_bsp(tmp_path)
    assert _edit_bsp_yaml_value(str(bsp), "standalone_stdin", "ps7_uart_1")
    assert values(bsp)["standalone_stdin"] == "'ps7_uart_1'"


def test_an_unknown_name_changes_no_value(tmp_path):
    bsp = write_bsp(tmp_path)
    before = values(bsp)
    assert not _edit_bsp_yaml_value(str(bsp), "xiltimer_tick_timers", "ps7_scutimer_0")
    assert values(bsp) == before
