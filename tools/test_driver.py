"""afcACE with AFC stubbed out: broken-filament detection on both sensor
paths, and the runout-path early feed + resumed load. python tools/test_driver.py"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def stub(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


stub("extras")
stub("extras.AFC_utils", ERROR_STR="{import_lib} {trace}")
stub("extras.AFC_lane", AFCLaneState=types.SimpleNamespace(TOOL_LOADING="loading", TOOL_LOADED="loaded"), ONLY_LOAD_TYPES=[], EXCLUDE_TYPES=[])
stub("extras.AFC_unit", afcUnit=object)
stub("extras.AFC_OpenAMS", _ams_box_logo=None, _ams_box_logo_error=None)
sys.path.insert(0, ROOT)
import AFC_ACE  # noqa: E402


class Sensor:
    def __init__(self, present):
        self.runout_helper = types.SimpleNamespace(filament_present=present)


def run(path, frame, tool, enable_tool_runout=False, tail=False):
    calls = []
    ace = object.__new__(AFC_ACE.afcACE)
    ace._last_prep, ace._tail_pending = {0: True}, ({"lane1"} if tail else set())
    ace._last_rfid = {}
    ace._empty_streak = {}
    ace.hub_sensor_name = "filament_sensor" if path in ("runout", "hybrid") else None
    ace.toolhead_sensor_name = None
    ace.logger = types.SimpleNamespace(error=print, info=print)
    ace.printer = types.SimpleNamespace(
        lookup_object=lambda n: Sensor(frame))
    hub = types.SimpleNamespace(is_virtual_pin=lambda: True, enable_runout=False, state=True)
    extruder = types.SimpleNamespace(
        tool_start="hotend:PB2" if path in ("toolhead", "hybrid") else None,
        enable_runout=enable_tool_runout)
    lane = types.SimpleNamespace(
        name="lane1", hub_obj=hub, extruder_obj=extruder, tool_loaded=True,
        prep_state=True, loaded_to_hub=True, runout_lane=None,
        get_toolhead_pre_sensor_state=lambda: tool,
        handle_load_runout=lambda t, state: None,
        handle_toolhead_runout=lambda sensor=None: calls.append(sensor))
    ace.monitor_only = False
    ace.name = "ACE_1"
    ace.afc = types.SimpleNamespace(function=types.SimpleNamespace(is_paused=lambda: False))
    ace._sync_lane("lane1", lane, 0, {"slots": [{"status": "ready"}]}, 0.0)
    return calls


# runout path: frame sensor empty with the spool still in -> break pause
assert run("runout", frame=False, tool=None) == ["hub"]
assert run("runout", frame=True, tool=None) == []
# an endless-spool tail passing the sensor is not a break
assert run("runout", frame=False, tool=None, tail=True) == []
# toolhead path: same on the toolhead sensor
assert run("toolhead", frame=None, tool=False) == ["tool_start"]
assert run("toolhead", frame=None, tool=True) == []
# AFC's own toolhead runout armed -> AFC handles it, not the driver
assert run("toolhead", frame=None, tool=False, enable_tool_runout=True) == []
# hybrid: break watches toolhead (not hub); hub-only/toolhead-only unchanged above
assert run("hybrid", frame=True, tool=False) == ["tool_start"]
assert run("hybrid", frame=True, tool=True) == []


def path_kind(path):
    """Single-sensor includes must not flip to hybrid without both sensors."""
    ace = object.__new__(AFC_ACE.afcACE)
    ace.hub_sensor_name = "filament_sensor" if path in ("runout", "hybrid") else None
    ace.toolhead_sensor_name = None
    ace.printer = types.SimpleNamespace(lookup_object=lambda n: Sensor(True))
    hub = types.SimpleNamespace(is_virtual_pin=lambda: True)
    ext = types.SimpleNamespace(
        tool_start="hotend:PB2" if path in ("toolhead", "hybrid") else None)
    lane = types.SimpleNamespace(
        hub_obj=hub, extruder_obj=ext,
        get_toolhead_pre_sensor_state=lambda: True)
    kind = ace._path_sensor(lane)
    return None if kind is None else kind[0]


assert path_kind("runout") == "hub"
assert path_kind("toolhead") == "tool_start"
assert path_kind("hybrid") == "hybrid"
print("ok")


# Runout path, TOOL_LOAD split in two: the early (cold) feed homes on the
# frame sensor and does the blind bowden push; the resumed call only engages
# the gears. It used to restart the load and refuse on the lit sensor.
def load(frame_after_feed=True, protocol="ace1", sync_load_mm=None):
    feeds, state = [], {"frame": False}
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only, ace.protocol = "ACE_1", False, protocol
    ace.hub_sensor_name, ace.toolhead_sensor_name = "filament_sensor", None
    ace.hub_clear_mm, ace.bowden_overshoot, ace.feed_speed = 110, 300, 50
    ace.sensor_approach_mm, ace.sensor_approach_speed = 30, 15
    ace.sync_load_mm = sync_load_mm
    ace._slot_map, ace._early_feed, ace._operation_active = {"lane1": 0}, None, False
    ace._assist_slot = ace._assist_gen = None
    ace._last_fed_mm = 0.0
    ace.logger = types.SimpleNamespace(error=print, info=print, warning=print)
    ace.printer = types.SimpleNamespace(
        lookup_object=lambda n: Sensor(state["frame"]))
    ace.afc = types.SimpleNamespace(
        afcDeltaTime=types.SimpleNamespace(log_with_time=lambda m: None),
        move_e_pos=lambda *a, **k: feeds.append(("extrude", a[0])), save_vars=lambda: None,
        function=types.SimpleNamespace(in_print=lambda: False),
        error=types.SimpleNamespace(handle_lane_failure=lambda *a, **k: None))
    ace._get_status = lambda **k: {"slots": [{"status": "ready"}]}
    ace.lane_loading = lambda lane, gcmd=None: None
    ace._park = lambda ext: None
    ace._set_assist = lambda slot, on: feeds.append(("assist", on))
    ace._sync_load = lambda slot, ext, mm: (feeds.append(("sync", mm)), (True, ""))[1]

    def feed_until(slot, fn, length, speed, extend=True):
        feeds.append(("homed" if fn else "blind", length))
        if fn:
            state["frame"] = frame_after_feed
        return True, ""
    ace._feed_until = feed_until
    # _home_hub uses feed-assist on hardware; keep the early-feed length check
    # on the stubbed _feed_until path.
    ace._home_hub = lambda slot, fn, dist: feed_until(
        slot, fn, dist + ace.bowden_overshoot, ace.feed_speed)
    hub = types.SimpleNamespace(is_virtual_pin=lambda: True, afc_bowden_length=810)
    ext = types.SimpleNamespace(tool_start=None, enable_runout=True, tool_stn=5,
                                tool_load_speed=8, tool_end=None)
    lane = types.SimpleNamespace(name="lane1", hub_obj=hub, extruder_obj=ext,
                                 dist_hub=1200, sync_to_extruder=lambda **k: None)
    ace._tail_in_bowden = lambda l: False
    assert ace._load_inner(lane, ext, to_sensor=True)
    early = list(feeds)
    feeds.clear()
    ace._early_feed = ("lane1", True)
    assert ace.unit_load_lane(lane, ext)
    return early, feeds, ace


early, resumed, ace = load()
assert early == [("homed", 1500), ("blind", 810)], early
# an ACE Pro arms assist once the gears have it
assert resumed == [("sync", 5), ("assist", True)], resumed


# Hybrid early feed: hub home then approach toolhead (no blind bowden).
# Toolhead-only / runout-only paths above must stay unchanged.
def load_hybrid():
    feeds, state = [], {"hub": False, "tool": False}
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only, ace.protocol = "ACE_1", False, "ace1"
    ace.hub_sensor_name, ace.toolhead_sensor_name = "filament_sensor", None
    ace.hub_clear_mm, ace.bowden_overshoot, ace.feed_speed = 80, 300, 50
    ace.sensor_approach_mm, ace.sensor_approach_speed = 30, 15
    ace.sync_load_mm = 8
    ace._slot_map, ace._early_feed, ace._operation_active = {"lane1": 0}, None, False
    ace._assist_slot = ace._assist_gen = None
    ace._last_fed_mm = 0.0
    ace.logger = types.SimpleNamespace(error=print, info=print, warning=print)
    ace.printer = types.SimpleNamespace(
        lookup_object=lambda n: Sensor(state["hub"]))
    ace.afc = types.SimpleNamespace(
        afcDeltaTime=types.SimpleNamespace(log_with_time=lambda m: None),
        move_e_pos=lambda *a, **k: None, save_vars=lambda: None,
        function=types.SimpleNamespace(in_print=lambda: False),
        error=types.SimpleNamespace(handle_lane_failure=lambda *a, **k: None))
    ace._get_status = lambda **k: {"slots": [{"status": "ready"}]}
    ace.lane_loading = lambda lane, gcmd=None: None
    ace._park = lambda ext: None
    ace._set_assist = lambda *a: None
    ace._sync_load = lambda *a: (True, "")
    ace._tail_in_bowden = lambda l: False

    def feed_until(slot, fn, length, speed, extend=True):
        feeds.append(("hub" if fn else "blind", length))
        if fn:
            state["hub"] = True
        return True, ""

    def approach(slot, fn, near, far):
        feeds.append(("tool", far))
        state["tool"] = True
        return True, ""

    ace._feed_until = feed_until
    ace._approach_sensor = approach
    ace._home_hub = lambda slot, fn, dist: feed_until(
        slot, fn, dist + ace.bowden_overshoot, ace.feed_speed)
    hub = types.SimpleNamespace(is_virtual_pin=lambda: True, afc_bowden_length=700)
    ext = types.SimpleNamespace(
        tool_start="hotend:PB2", enable_runout=False, tool_stn=51.5,
        tool_load_speed=8, tool_end=None)
    lane = types.SimpleNamespace(
        name="lane1", hub_obj=hub, extruder_obj=ext, dist_hub=1200,
        sync_to_extruder=lambda **k: None,
        get_toolhead_pre_sensor_state=lambda: state["tool"])
    assert ace._path_sensor(lane)[0] == "hybrid"
    assert ace._load_inner(lane, ext, to_sensor=True)
    return feeds


assert load_hybrid() == [("hub", 1500), ("tool", 700)]
# Runout early feed still blind-bowdens after hub (hybrid must not change it)
early, _, _ = load()
assert early == [("homed", 1500), ("blind", 810)], early
print("hybrid load ok")

# ACE 2: the runout path load ends with the extruder still, so assist is
# left to the status poll (armed on a still extruder it pushes into the
# stopped gears); with an extruder-only pull after the sync it is armed
# right before that pull.
_, resumed, ace = load(protocol="ace2")
assert resumed == [("sync", 5)], resumed
assert (ace._assist_slot, ace._assist_gen) == (0, None)
_, resumed, ace = load(protocol="ace2", sync_load_mm=2)
assert resumed == [("sync", 2), ("assist", True), ("extrude", 3)], resumed
print("ok")


# Bypass: AFC's virtual bypass gives the path sensor its runout pause back,
# and turning it off restores the ACE's muted setup. Two units on one path
# apply it once.
class GcmdError(Exception):
    pass


def bypass_unit(path, afc_state, frame):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.bypass_runout_distance = "ACE_1", 770.0
    ace.hub_sensor_name = "filament_sensor" if path == "runout" else None
    ace.toolhead_sensor_name = None
    ace.logger = types.SimpleNamespace(error=print, info=lambda m: None)
    fila = types.SimpleNamespace(runout_helper=types.SimpleNamespace(sensor_enabled=False))
    ext = types.SimpleNamespace(tool_start="hotend:PB2" if path == "toolhead" else None,
                                enable_runout=False, enable_runout_in_bypass=False,
                                fila_tool_start=fila if path == "toolhead" else None)
    hub = types.SimpleNamespace(is_virtual_pin=lambda: True)
    lane = types.SimpleNamespace(name="lane1", extruder_obj=ext, hub_obj=hub,
                                 get_toolhead_pre_sensor_state=lambda: frame.filament_present)
    ace.lanes, ace._slot_map = {"lane1": lane}, {"lane1": 0}
    ace.printer = types.SimpleNamespace(lookup_object=lambda n: types.SimpleNamespace(runout_helper=frame))
    ace.afc = afc_state
    return ace, ext, fila


frame = types.SimpleNamespace(runout_gcode="stock", runout_distance=0, sensor_enabled=False,
                              filament_present=False)
scripts = []
afc = types.SimpleNamespace(state=False, current=None, printing=False)
afc.get_bypass_state = lambda: afc.state
afc.bypass = types.SimpleNamespace(name="virtual_bypass")
afc.function = types.SimpleNamespace(in_print=lambda: afc.printing)
a1, _, _ = bypass_unit("runout", afc, frame)
a2, _, _ = bypass_unit("runout", afc, frame)
for a in (a1, a2):
    a._sync_bypass()
assert frame.runout_gcode == "stock" and not frame.sensor_enabled
afc.state = True
for a in (a1, a2):
    a._sync_bypass()
assert frame.sensor_enabled and frame.runout_distance == 770.0
assert frame.runout_gcode.render().endswith("\nPAUSE")
frame.filament_present = True  # refilled within the runout distance
assert frame.runout_gcode.render() == ""
afc.state = False
for a in (a1, a2):
    a._sync_bypass()
assert (frame.runout_gcode, frame.runout_distance, frame.sensor_enabled) == ("stock", 0, False)
assert not hasattr(frame, "_afc_ace_saved")

t, ext, fila = bypass_unit("toolhead", afc, frame)
afc.state = True
t._sync_bypass()
assert ext.enable_runout and ext.enable_runout_in_bypass and fila.runout_helper.sensor_enabled
afc.state = False
t._sync_bypass()
assert not (ext.enable_runout or ext.enable_runout_in_bypass or fila.runout_helper.sensor_enabled)


# AFC_ACE_BYPASS: unloads a loaded lane first, refuses mid-print and while
# the bypass spool is still in the path sensor
def run_bypass(enable, current=None, printing=False, present=False):
    frame.filament_present, afc.current, afc.printing = present, current, printing
    del scripts[:]

    def script(s):
        scripts.append(s)
        if s == "TOOL_UNLOAD":
            afc.current = None
        if s.startswith("SET_FILAMENT_SENSOR"):
            afc.state = s.endswith("1")
    a1.gcode = types.SimpleNamespace(run_script_from_command=script)
    gcmd = types.SimpleNamespace(get_int=lambda k, d, **kw: d if enable is None else enable,
                                 respond_info=lambda m: None,
                                 error=GcmdError)
    try:
        a1.cmd_AFC_ACE_BYPASS(gcmd)
    except GcmdError as e:
        return str(e)
    return scripts


afc.state = False
assert run_bypass(1, current="lane2") == ["TOOL_UNLOAD", "SET_FILAMENT_SENSOR SENSOR=virtual_bypass ENABLE=1"]
assert frame.sensor_enabled  # applied at once, not at the next poll
assert "still in the path sensor" in run_bypass(0, present=True)
assert run_bypass(None) == ["SET_FILAMENT_SENSOR SENSOR=virtual_bypass ENABLE=0"]  # toggles
assert not frame.sensor_enabled
assert "Not during a print" in run_bypass(1, printing=True)
print("ok")


# Feed assist arming from the status poll: an ACE Pro whenever it was never
# armed on this connection; an ACE 2 also after an assist error, but only
# while the extruder moves forward (a still one would be pushed into).
def needs(protocol, gen, ace2_state=0, velocity=0.0, slot=0, monitor=False):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.protocol, ace.monitor_only = protocol, monitor
    ace._assist_slot, ace._assist_gen = slot, gen
    ace.transport = types.SimpleNamespace(generation=1)
    ace.reactor = types.SimpleNamespace(monotonic=lambda: 0.0)
    report = types.SimpleNamespace(get_status=lambda t: {"live_extruder_velocity": velocity})
    ace.printer = types.SimpleNamespace(lookup_object=lambda n: report)
    return ace._assist_needs_arming({"slots": [{"ace2_state": ace2_state}]})


assert needs("ace1", gen=None) and not needs("ace1", gen=1)
assert not needs("ace1", gen=None, monitor=True) and not needs("ace1", gen=None, slot=None)
assert not needs("ace2", gen=None) and needs("ace2", gen=None, velocity=3.0)
assert not needs("ace2", gen=1, ace2_state=131) and needs("ace2", gen=1, ace2_state=131, velocity=3.0)
assert not needs("ace2", gen=1, velocity=3.0)          # armed and fine: leave it
assert not needs("ace2", gen=None, velocity=-2.0)      # retracting is not pulling
print("ok")


# Toolhead-path approach phases: an ACE 2's fast phase leaves room for the
# insert preload (tip up to 750 mm out), and the slow rest covers what is left.
def phases(protocol, far, hit_at):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.protocol, ace.sensor_approach_mm = protocol, 30.0
    ace.sensor_approach_speed, ace.feed_speed = 15, 50
    ace.logger = types.SimpleNamespace(warning=print)
    fed, calls = [0.0], []

    def feed_until(slot, fn, length, speed, extend=True):
        calls.append((round(length), speed))
        if fed[0] + length >= hit_at:
            fed[0] = hit_at
            return True, ""
        fed[0] += length
        return (False, AFC_ACE.NOT_REACHED) if not extend else (False, "budget")
    ace._feed_until = feed_until
    ok, _ = ace._approach_sensor(0, lambda: fed[0] >= hit_at, 95, far)
    return ok, calls


# ACE Pro, tip at the slot: slow near, fast, slow approach, as before
assert phases("ace1", 508, 500) == (True, [(95, 15), (383, 50), (30, 15)])
# ACE 2 with a 900 mm tube, tagless spool (short preload): the fast phase
# stops short of where a full 750 mm preload would put the tip, the rest is
# slow and asked for in one go (it used to be 30 mm, extendable to 560)
assert phases("ace2", 908, 900) == (True, [(95, 15), (33, 50), (780, 15)])
# ... and after a full preload (sensor 150 mm from the tip) the fast phase
# still ends short of the sensor; the sensor is reached slowly
ok, calls = phases("ace2", 908, 150)
assert ok and calls[:2] == [(95, 15), (33, 50)] and 95 + 33 < 150 and calls[2][1] == 15
# Every park before a load extrudes goes to purge_park_cmd (COSMOS's purge
# spot, off the tray's v-slot), falling back to AFC's park_cmd.
def park(purge_park_cmd):
    sent = []
    ace = object.__new__(AFC_ACE.afcACE)
    ace.purge_park_cmd = purge_park_cmd
    ace.afc = types.SimpleNamespace(park=True, park_cmd="MOVE_TO_TRAY")
    ace.gcode = types.SimpleNamespace(run_script_from_command=sent.append)
    ace._park(types.SimpleNamespace(name="extruder"))
    return sent


assert park("_AFC_ACE_PURGE_SPOT") == ["_AFC_ACE_PURGE_SPOT EXTRUDER=extruder"]
assert park(None) == ["MOVE_TO_TRAY EXTRUDER=extruder"]
# AFC_ACE_RESET (and eject): filament at the path sensor may reach into the
# toolhead, so heat, cut and pull it out of the gears before the ACE
# retracts; an uncut filament cannot be retracted. Behind the sensor: no cut.
def reset(sensor_lit):
    calls = []
    ace = object.__new__(AFC_ACE.afcACE)
    ace.monitor_only = False
    ace.hub_sensor_name, ace.toolhead_sensor_name = None, None
    ace._slot_map, ace._early_feed, ace._operation_active = {"lane3": 2}, None, False
    ace.logger = types.SimpleNamespace(error=print, info=print)
    ace.afc = types.SimpleNamespace(
        capture_toolhead_temp=lambda: calls.append("capture") or {},
        _check_extruder_temp=lambda lane: calls.append("heat"),
        restore_toolhead_temp=lambda st: calls.append("restore"),
        move_e_pos=lambda dist, *a, **k: calls.append(("E", dist)),
        do_tool_cut_tip_form=lambda lane, ext, gcmd=None: calls.append("cut"))
    ext = types.SimpleNamespace(tool_start="hotend:PB2", tool_unload_speed=15,
                                tool_stn_unload=32, tool_end_state=False,
                                tool_sensor_after_extruder=0)
    lane = types.SimpleNamespace(
        name="lane3", tool_loaded=False, hub_obj=types.SimpleNamespace(is_virtual_pin=lambda: True),
        extruder_obj=ext, get_toolhead_pre_sensor_state=lambda: sensor_lit,
        disable_buffer=lambda: None, sync_to_extruder=lambda **k: None,
        select_lane=lambda **k: None, unsync_to_extruder=lambda **k: None,
        tool_max_unload_attempts=2, short_move_dis=10)
    ace._retract_clear_of_sensors = lambda l, slot: (calls.append("ace retract"), (True, ""))[1]
    assert ace.reset_lane(lane)
    return calls


assert reset(True) == ["capture", "heat", ("E", -2), "cut", ("E", -32), "restore", "ace retract"], reset(True)
assert reset(False) == ["ace retract"]

# Cold unload: the melt zone is solid, so the pre-cut pull is skipped and
# the cut is what frees the filament. A hot nozzle keeps the pull.
def clear(temp):
    calls = []
    ace = object.__new__(AFC_ACE.afcACE)
    ace.afc = types.SimpleNamespace(
        move_e_pos=lambda dist, *a, **k: calls.append(("E", dist)),
        do_tool_cut_tip_form=lambda lane, ext, gcmd=None: calls.append("cut"))
    heater = types.SimpleNamespace(smoothed_temp=temp, min_extrude_temp=170.0)
    ext = types.SimpleNamespace(
        tool_unload_speed=15, tool_stn_unload=32, tool_end_state=False,
        tool_sensor_after_extruder=0, get_heater=lambda: heater)
    lane = types.SimpleNamespace(
        disable_buffer=lambda: None, sync_to_extruder=lambda **k: None,
        select_lane=lambda **k: None, unsync_to_extruder=lambda **k: None,
        tool_max_unload_attempts=2, short_move_dis=10)
    ok, msg = ace._clear_toolhead(lane, ext)
    assert ok and msg == ""
    return calls

assert clear(40.0) == ["cut", ("E", -32)], clear(40.0)
assert clear(210.0) == [("E", -2), "cut", ("E", -32)], clear(210.0)
# units: auto, ACE Pro: the startup count sees a unit that is off USB for
# its ~0.5 s watchdog gap at the first look, and stays within 1.5 s
def count(visible):
    clock = [0.0]
    AFC_ACE.time = types.SimpleNamespace(monotonic=lambda: clock[0],
                                         sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    AFC_ACE.scan_ace_ports = lambda: {u: "tty" for u, fn in visible.items() if fn(clock[0])}
    try:
        return AFC_ACE.count_ace_units("ace1", "auto"), clock[0]
    finally:
        AFC_ACE.time = time_mod


import time as time_mod  # noqa: E402
scan_ports = AFC_ACE.scan_ace_ports
n, waited = count({"1-1.4": lambda t: True, "1-1.4.3": lambda t: not 0.0 <= t < 0.5})
assert (n, waited) == (2, 1.5), (n, waited)
AFC_ACE.scan_ace_ports = scan_ports

# An ACE Pro slot keeps its last tag after the spool leaves (seen live: an
# empty slot, rfid 0, still naming the old spool); only rfid 2 is a live tag
t = object.__new__(AFC_ACE.AceTransport)
t._status_lock, t._log_state_change = __import__("threading").Lock(), lambda s: None
old = {"sku": "AHPLDB-103", "type": "PLA", "color": [61, 84, 170]}
t._store_status({"ok": True, "response": {"result": {"slots": [
    dict(old, status="empty", rfid=0), dict(old, status="ready", rfid=2), dict(old)]}}})
assert [s["type"] for s in t._status["slots"]] == ["", "PLA", "PLA"]

# A runout with no runout lane pauses for a manual load: the next spool put
# into that lane is loaded and purged (TOOL_LOAD), but only while paused.
# With unload_on_runout off the spent spool is still booked in: it is
# booked out first.
def reload(paused, booked_in=False):
    ace = object.__new__(AFC_ACE.afcACE)
    ace._last_prep, ace._tail_pending, ace._last_rfid = {0: False}, {"lane1"}, {}
    ace._empty_streak, ace._stage_pending = {}, set()
    ace._reload_lane = None
    ace.hub_sensor_name, ace.toolhead_sensor_name = None, None
    ace.monitor_only, ace.name, ace._operation_active = False, "ACE_1", False
    ace.logger = types.SimpleNamespace(error=print, info=lambda m: None)
    ace.afc = types.SimpleNamespace(function=types.SimpleNamespace(is_paused=lambda: paused))
    ace._seed_spool_weight = ace._publish_lane = lambda lane: None
    ace._schedule_stage_behind_hub = lambda name: None
    ran = []
    ace._tail_unload = lambda lane, slot: ran.append("tail_unload")
    ace.gcode = types.SimpleNamespace(run_script=ran.append)
    ace.reactor = types.SimpleNamespace(register_callback=lambda cb: cb(0.0))
    extruder = types.SimpleNamespace(tool_start="hotend:PB2", enable_runout=False, lane_loaded=None)
    lane = types.SimpleNamespace(
        name="lane1", hub_obj=None, extruder_obj=extruder, tool_loaded=True, runout_lane=None,
        get_toolhead_pre_sensor_state=lambda: False, handle_load_runout=lambda t, state: None)
    # last_prep is False so empty debounce does not hold the first empty frame.
    ace.lanes = {"lane1": lane}
    ace._sync_lane("lane1", lane, 0, {"slots": [{"status": "empty"}]}, 0.0)
    assert ace._reload_lane == ("lane1" if paused else None)
    lane.tool_loaded = False
    extruder.lane_loaded = "lane1" if booked_in else None
    ace._sync_lane("lane1", lane, 0, {"slots": [{"status": "ready"}]}, 1.0)
    assert ace._reload_lane is None
    return ran


assert reload(paused=True) == ["TOOL_LOAD LANE=lane1"]
assert reload(paused=True, booked_in=True) == ["tail_unload", "TOOL_LOAD LANE=lane1"]
assert reload(paused=False) == []
print("ok")


# The ACE's own insert preload during a homing feed (seen live: slot 1 read
# "empty", then "preload", mid-load): status records it, and the feed waits
# it out and homes once more. A failure without a preload is not retried.
t = object.__new__(AFC_ACE.AceTransport)
t._status_lock, t._log_state_change = __import__("threading").Lock(), lambda s: None
t._preload_at = {}
t._store_status({"ok": True, "response": {"result": {"slots": [
    {"status": "preload"}, {"status": "ready"}]}}})
assert t.preloaded_since(0, 0.0) and not t.preloaded_since(1, 0.0)


def home(results, preloaded):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.logger = "ACE_1", types.SimpleNamespace(info=lambda m: None)
    ace.transport = types.SimpleNamespace(preloaded_since=lambda slot, since: preloaded)
    waits = []
    ace._wait_motion_idle = lambda slot, timeout, settle=0.0: (waits.append(timeout), True)[1]
    results = list(results)
    ok, _ = ace._home(0, lambda: results.pop(0))
    return ok, len(waits), len(results)


assert home([(True, "")], preloaded=True) == (True, 0, 0)
assert home([(False, "sensor lost after feed stop"), (True, "")], preloaded=True) == (True, 1, 0)
assert home([(False, "x"), (False, "x")], preloaded=True) == (False, 1, 0)
assert home([(False, "x"), (True, "")], preloaded=False) == (False, 0, 1)


# A lost motion reply waits for the ACE to come back on USB instead of
# failing on the first status read; a homed move whose sensor has not
# tripped is then resent
def lost_reply(statuses):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.logger = types.SimpleNamespace(info=lambda m: None)
    clock = [0.0]
    ace.reactor = types.SimpleNamespace(monotonic=lambda: clock[0],
                                        pause=lambda t: clock.__setitem__(0, t))
    sent = []
    ace._rpc = lambda m, p: (sent.append(m),
                             {"ok": False, "sent": True, "error": "read failed"}
                             if len(sent) == 1 else {"ok": True})[1]
    statuses = list(statuses)
    ace._get_status = lambda strict=False: statuses.pop(0) if statuses else None
    res = ace._motion_rpc(0, "unwind_filament", {"index": 0, "length": 300, "speed": 75},
                          done_fn=lambda: False)
    return res.get("ok"), len(sent)


idle = {"status": "ready", "slots": [{"status": "ready"}]}
assert lost_reply([None, None, idle]) == (True, 2)
assert lost_reply([]) == (False, 1)
print("ok")


# Bowden calibration times one continuous feed. A chunked feed would report
# the end of the 200 mm chunk that was running when the sensor tripped.
def measure(trip_at, speed=50.0, cap=1200.0, already=False):
    ace = object.__new__(AFC_ACE.afcACE)
    ace._slot_map = {"lane1": 0}
    ace._operation_active = False
    ace._last_fed_mm = 0.0
    clock = [0.0]
    ace.reactor = types.SimpleNamespace(
        monotonic=lambda: clock[0],
        pause=lambda until: clock.__setitem__(0, max(clock[0], until)))
    state = {"fed": already, "moving": False}
    ace._motion_rpc = lambda *a, **k: (state.__setitem__("moving", True), {"ok": True})[1]
    ace._get_status = lambda strict=False: {
        "status": "busy" if state["moving"] else "ready",
        "slots": [{"status": state.get("slot", "shifting" if state["moving"] else "ready")}]}
    ace._slot_info = lambda slot, status: (status.get("slots") or [{}])[0]
    ace._motion_active = lambda slot, status: status.get("status") == "busy"
    def halt(slot, method):
        state["moving"] = False
        return True, ""
    ace._halt = halt
    ace._stop_motion = lambda slot, method: {"ok": True}
    lane = types.SimpleNamespace(name="lane1")
    def sensor():
        # Stay "busy" for the first 0.4 s, then "feeding", so a timer that
        # starts on busy reports a longer distance than the feed.
        if state["moving"] and clock[0] + 1e-6 >= 0.5:
            state["slot"] = "feeding"
        if state.get("slot") == "feeding" and clock[0] + 1e-6 >= trip_at:
            state["fed"] = True
        return state["fed"]
    return ace._measure_to_sensor(lane, sensor, cap, speed)

# Feeding starts at 0.5 s. A trip at 15.5 s, at 50 mm/s, is 750 mm.
# A timer that starts while the slot is still shifting reports more.
assert measure(15.5) == (True, "", 750.0), measure(15.5)
assert measure(0.0, already=True) == (True, "", 0.0)
print("ok")


# Insert staging must wait for an unload to finish parking, not only for
# the hub sensor to clear. Unload stops at the sensor, then retracts
# hub_clear_mm; feeding the next lane during that park jams the merger.
def stage_wait(hub_at_start, busy_at_start, events):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only = "ACE_1", False
    ace._operation_active = busy_at_start
    logs = []
    ace.logger = types.SimpleNamespace(info=logs.append, error=print)
    ace.afc = types.SimpleNamespace(
        function=types.SimpleNamespace(in_print=lambda: False))
    clock = [0.0]
    hub = [hub_at_start]
    pauses = [0]
    script = list(events)

    def pause(until):
        clock[0] = until
        pauses[0] += 1
        if script and pauses[0] >= script[0][0]:
            _, hub_now, busy_now = script.pop(0)
            hub[0] = hub_now
            ace._operation_active = busy_now

    ace.reactor = types.SimpleNamespace(monotonic=lambda: clock[0], pause=pause)
    ace.lanes = {"lane1": types.SimpleNamespace(tool_loaded=False, prep_state=True)}
    ok = ace._wait_hub_clear("lane1", lambda: hub[0])
    return ok, pauses[0], logs


# Hub already empty and ACE idle: stage immediately.
assert stage_wait(False, False, [])[0:2] == (True, 0)
# Sensor clears while unload is still parking: keep waiting until idle.
ok, pauses, logs = stage_wait(True, False, [
    (2, False, True),    # hub sensor clear, unload still retracting
    (5, False, False),   # park finished
])
assert ok and pauses == 5, (ok, pauses, logs)
assert any("hub empty" in m and "feeding lane1" in m for m in logs), logs
assert not any("feeding lane1" in m for m in logs[:-1]), logs
# Insert while the unload park is already running, hub already dark.
ok, pauses, logs = stage_wait(False, True, [(3, False, False)])
assert ok and pauses == 3, (ok, pauses, logs)
assert any("still moving" in m for m in logs), logs
# Spool pulled while waiting cancels the stage.
def stage_pulled():
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only, ace._operation_active = "ACE_1", False, True
    ace.logger = types.SimpleNamespace(info=lambda m: None, error=print)
    ace.afc = types.SimpleNamespace(
        function=types.SimpleNamespace(in_print=lambda: False))
    clock = [0.0]
    lane = types.SimpleNamespace(tool_loaded=False, prep_state=True)

    def pause(until):
        clock[0] = until
        lane.prep_state = False

    ace.reactor = types.SimpleNamespace(monotonic=lambda: clock[0], pause=pause)
    ace.lanes = {"lane1": lane}
    return ace._wait_hub_clear("lane1", lambda: False)

assert stage_pulled() is False

# Active printing holds staging. A pause does not: that is the runout window.
def stage_while(printing, paused):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only, ace._operation_active = "ACE_1", False, False
    ace.logger = types.SimpleNamespace(info=lambda m: None, error=print)
    ace.afc = types.SimpleNamespace(function=types.SimpleNamespace(
        is_printing=lambda: printing, is_paused=lambda: paused,
        in_print=lambda: printing or paused))
    clock = [0.0]
    state = {"printing": printing}

    def pause(until):
        clock[0] = until
        state["printing"] = False

    ace.afc.function.is_printing = lambda: state["printing"]
    ace.reactor = types.SimpleNamespace(monotonic=lambda: clock[0], pause=pause)
    ace.lanes = {"lane1": types.SimpleNamespace(
        tool_loaded=False, prep_state=True, extruder_obj=None)}
    return ace._wait_hub_clear("lane1", lambda: False)

assert stage_while(True, False) is True
assert stage_while(False, True) is True
print("ok")


# Runout reload waits until the new spool is parked behind the hub.
def reload_after_stage():
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only = "ACE_1", False
    ace._reload_after_stage = "lane1"
    ace._unstaged, ace._tip_unknown, ace._stage_pending = {"lane1"}, set(), set()
    ace.hub_sensor_name = "filament_sensor"
    ace.logger = types.SimpleNamespace(error=lambda m: None, info=lambda m: None)
    ace.afc = types.SimpleNamespace(
        function=types.SimpleNamespace(is_paused=lambda: True))
    ace.printer = types.SimpleNamespace(lookup_object=lambda n, default=None: None)
    lane = types.SimpleNamespace(
        name="lane1", prep_state=True, tool_loaded=False, loaded_to_hub=False,
        hub_obj=types.SimpleNamespace(is_virtual_pin=lambda: True))
    ace.lanes = {"lane1": lane}
    ran = []
    ace._reload = lambda name: ran.append(name)
    ace._reload_staged_lane("lane1")
    blocked = list(ran)
    ace._mark_parked(lane)
    ace._reload_after_stage = "lane1"
    ace._reload_staged_lane("lane1")
    return blocked, ran

assert reload_after_stage() == ([], ["lane1"])
print("ok")


# Every ACE move takes the path lock. A forward LANE_MOVE stops at the hub,
# and a load refuses to start while that lock is held or another tip is unknown.
def lane_jog(distance, hub_lit=False, busy=False, unknown=None):
    calls = []
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only = "ACE_1", False
    ace._operation_active = busy
    ace._tip_unknown = set(unknown or ())
    ace.hub_sensor_name = "filament_sensor"
    ace.toolhead_sensor_name = None
    ace.sensor_approach_speed, ace.feed_speed, ace.retract_speed = 15, 50, 75
    ace.hub_clear_mm = 80
    ace.logger = types.SimpleNamespace(error=lambda m: calls.append(("err", m)),
                                       info=lambda m: None)
    hub = [hub_lit]
    ace.printer = types.SimpleNamespace(
        lookup_object=lambda n, default=None: (
            Sensor(hub[0]) if n == "filament_switch_sensor filament_sensor" else default))
    lane = types.SimpleNamespace(
        name="lane1", loaded_to_hub=True,
        hub_obj=types.SimpleNamespace(is_virtual_pin=lambda: True),
        extruder_obj=types.SimpleNamespace(tool_start=None))
    ace._slot_map = {"lane1": 0}
    ace.lanes = {"lane1": lane}
    ace._retract_cap = lambda cur: 2000.0

    def feed_until(slot, fn, length, speed, extend=True):
        calls.append(("feed", length, speed, ace._operation_active))
        if fn is not None and length >= 400:
            hub[0] = True
            return True, ""
        return False, AFC_ACE.NOT_REACHED

    def retract(slot, length, speed):
        calls.append(("retract", length, ace._operation_active))
        hub[0] = False
        return True, ""

    ace._feed_until = feed_until
    ace._retract = retract
    ace.lane_move(lane, distance, None)
    return calls, lane.loaded_to_hub, ace._operation_active


# Short forward jog stops short of the hub and holds the lock while moving.
calls, ready, busy = lane_jog(50)
assert calls == [("feed", 50, 15, True)] and ready and not busy, (calls, ready, busy)
# A long forward jog stops when the hub trips, and the tip is no longer parked.
calls, ready, busy = lane_jog(500)
assert calls[0] == ("feed", 500, 15, True) and not ready and not busy, (calls, ready)
# Hub already lit: do not feed further into the bowden.
calls, ready, busy = lane_jog(50, hub_lit=True)
assert calls and calls[0][0] == "err" and not busy, calls
# Busy path refuses the jog.
calls, ready, busy = lane_jog(50, busy=True)
assert calls and calls[0][0] == "err", calls
# Another lane's unknown tip refuses a forward jog, not a retract.
calls, ready, busy = lane_jog(50, unknown={"lane3"})
assert calls and calls[0][0] == "err", calls
calls, ready, busy = lane_jog(-40, unknown={"lane3"})
assert calls == [("retract", 40, True)] and not busy, calls
print("ok")


def load_refused(busy=False, unknown=None):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only = "ACE_1", False
    ace._operation_active = busy
    ace._tip_unknown = set(unknown or ())
    ace._early_feed = None
    ace.logger = types.SimpleNamespace(error=lambda m: None, info=lambda m: None)
    ace.printer = types.SimpleNamespace(lookup_object=lambda n: None)
    lane = types.SimpleNamespace(name="lane1")
    ext = types.SimpleNamespace()
    return ace.unit_load_lane(lane, ext)


assert load_refused(busy=True) is False
assert load_refused(unknown={"lane3"}) is False
print("ok")


# A failed stage retracts the lane. If that retract cannot clear the hub,
# the tip stays unknown and the lane is not loadable.
def recover(retract_ok, hub_after):
    ace = object.__new__(AFC_ACE.afcACE)
    ace.name, ace.monitor_only = "ACE_1", False
    ace.hub_sensor_name = "filament_sensor"
    ace.logger = types.SimpleNamespace(error=lambda m: None, info=lambda m: None)
    hub = [True]
    ace.printer = types.SimpleNamespace(
        lookup_object=lambda n, default=None: (
            Sensor(hub[0]) if n == "filament_switch_sensor filament_sensor" else default))
    ace._retract_clear_of_sensors = lambda lane, slot: (
        (hub.__setitem__(0, hub_after), (retract_ok, "" if retract_ok else "stuck"))[1])
    lane = types.SimpleNamespace(
        name="lane1", loaded_to_hub=True,
        hub_obj=types.SimpleNamespace(is_virtual_pin=lambda: True))
    ok = ace._recover_unknown_tip(lane, 0, "stage failed")
    return ok, lane.loaded_to_hub, set(ace._tip_unknown), ace._lane_loadable("lane1", True)


assert recover(True, False) == (True, True, set(), True)
assert recover(False, True) == (False, False, {"lane1"}, False)
print("ok")
