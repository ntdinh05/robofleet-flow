# RoboFleet signal flow

A local web page that shows the robot's ROS 2 nodes and the signals between them. It works out the graph from the code in `~/robofleet_ws`, and shows what is really running on top of it.

```bash
./run.sh            # then open http://localhost:8400
```

If you ran `field/setup.sh`, the viewer already starts at boot, so just open the page. `./run.sh` would find the port taken. After pulling new code, restart it:

```bash
sudo systemctl restart robofleet-flow     # its log: journalctl -u robofleet-flow
```

From another computer, forward the port first: `ssh -L 8400:localhost:8400 <user>@<robot>`.

It needs ROS 2 Humble and nothing else: no npm, no build and no internet.

## Using it

- **Point** at a node or signal to see what it does, where its code is, message type, rate and latest message. **Click** to keep it selected.
- **Moving dots** mean messages are arriving right now. Faster signals move faster.
- **Setup** picks which launch configuration to draw. **Watch** picks the running system: the robot (domain 0), or a simulation started with `scripts/sim.sh`.
- **View** has the options used less often: show the robot model and transforms, show unconnected signals, fit to screen.
- **Save a file** in the workspace and the page updates in a second or two, listing what changed. Launch files, Python and C++ nodes, configs and shell scripts all count, and no rebuild is needed. If the code has an error, the last good graph stays up with the error above it.

## Live data

The strip under the header shows, about ten times a second:

| | |
|---|---|
| **Speed to motors** | The command after the obstacle brake, or 0 while the e-stop is on. The chart compares it with what was asked for. |
| **Turning** | The turn command sent to the motors, left or right. |
| **Speed setting** | What the D-pad has set. The robot doesn't publish it, so it appears once you drive or tap the D-pad. |
| **In control** | Controller or navigation. It warns when an idle controller is overriding navigation. |
| **In front** | Nearest distance-sensor reading. |
| **Beacon** | Distance by GPS, when both positions are known. |
| **Latest warning** | From the robot's log. Motor faults also show by the e-stop. |

Speeds are commands, not measurements: nothing on the robot publishes real wheel speed or battery level.

## Controller and e-stop

The badge at the top always says whether the e-stop is **STOPPED**, **RELEASED** or **unknown**. Click it to show or hide the controller, which lights up what is pressed on the real one, outlines what to press next, and lists what each button does. Under it is what was **just pressed** and what that does; even a quick tap shows.

- It shows what the `e_stop` node says, not the motors themselves. If a motor controller dropped out, the robot stays still although the e-stop is released: press Cross, then Options.
- If messages stop, or the page loses the robot, it says unknown within about 3 seconds instead of showing the last state.
- If it says the viewer is out of date, the running server is older than the page: restart it.
- It only displays. Nothing on the page can stop or release the robot.
- Button numbers are in `web/pad.js`, for a PS4 pad under the `hid-generic` driver. A test compares them with the robot's code.

## Recording and replay

- The viewer **records by itself** when follow mode starts on the robot (it looks for `mission_manager`) and stops 10 seconds after it ends. **Record** does the same by hand for whatever you are watching. Closing the page or losing WiFi doesn't stop a recording.
- Pick a recording under **Runs** to replay it. Drag the slider and the flowchart shows every node and signal at that moment. The event list says what happened in plain words: mode changes, e-stop, beacon lost, obstacle brake, goals, crashed nodes, warnings. Click one to jump there.
- The charts show distance to the beacon, speed asked for against speed sent to the motors, and both GPS tracks. Click a chart to jump.
- Runs are folders in `~/robofleet-runs`, and nothing deletes old ones. Recording stops when less than 2 GB of disk is left. Camera images, point clouds and costmaps are left out. `bag/` inside a run is a normal ROS bag.
- Run names and times come from the robot's clock, which can be wrong after a start without internet.

## In the field, without internet

The robot can make its own WiFi. Set it up once, on the robot:

```bash
sudo field/setup.sh           # undo with: sudo field/setup.sh --remove
```

That saves a hotspot without turning it on, allows the page to switch WiFi, and starts the viewer at every boot. Then use the **WiFi** button:

| | Join | Then |
|---|---|---|
| **Hotspot** | `RoboFleet` from your laptop | `ssh -L 8400:localhost:8400 <user>@10.42.0.1` |
| **Campus** | any internet, with Tailscale on | `ssh -L 8400:localhost:8400 <user>@<robot>` |

- **Switch to the hotspot before you leave campus WiFi.** Out of range, the page can't be reached to press the button.
- Stop the robot first. Switching cuts the page and SSH for up to a minute or two.
- If campus WiFi can't connect, the hotspot comes back within about 2 minutes. The hotspot also comes back after a reboot, until you switch to campus.
- The hotspot tells devices it has no internet, so a laptop can use a phone plugged in by USB for that.
- From a terminal: `sudo robofleet-net hotspot` or `sudo robofleet-net campus`.

## What it does to the robot

It reads the workspace and never writes to it. Launch files are evaluated, but the nodes in them are never started. (A launch file is Python, so code at its top level does run.)

The live view only subscribes. It has no publishers on robot topics, uses best-effort delivery so it can't hold a publisher back (except for the log, which needs reliable delivery), runs at low priority, and stops about 10 seconds after the last browser tab closes.

To notice follow mode, one small node (`_flow_recorder`) stays on the robot's domain while the viewer runs. Turn that off with `./run.sh --no-auto-record`. Recording uses `ros2 bag`, which subscribes to what it records and adds its own `rosbag2_recorder` node. Nothing here sends the robot commands.

The smoke tests refuse a domain that already has a node on it, so don't watch or record a domain before starting a test there.

The page can do two things besides look: record, and switch WiFi. The server only listens on the robot itself, so using it takes an SSH login, and other websites open in your browser can't press those buttons. Switching goes through `/usr/local/sbin/robofleet-net`, which accepts only `hotspot` or `campus`.

## How it works

| File | Job |
|---|---|
| `flow/launches.py` | Lists the nodes a launch file or shell script would start, with parameters and renamed topics |
| `flow/source.py` | Reads Python and C++ source for publishers, subscribers, services, actions and descriptions |
| `flow/graph.py` | Joins those into one graph, and compares two graphs |
| `flow/live.py` | Listens to a running system |
| `flow/merge.py` | Marks nodes as running, missing or extra |
| `flow/record.py` | Records runs, by itself or on request |
| `flow/replay.py` | Reads a run: one moment, the events, the chart lines |
| `flow/network.py`, `field/` | WiFi switching and its one-time setup |
| `web/live.js` | The live data strip |
| `web/pad.js` | The controller panel and what it says |
| `flow/geo.py` | GPS distances |
| `flow/server.py` | Web server and file watcher |
| `web/` | The page |

**Descriptions** come from the docstring (Python) or comment (C++) above the node's class. Nodes without one, and installed packages such as Nav2, are described in `catalog.json`. **Setups** are listed in `scenarios.json`; launch files not listed there appear under "Other launch files".

## Limits

- The interfaces of installed packages (Nav2, EKF, `twist_mux`, GPS driver) are written by hand in `catalog.json` from knowledge of Humble. The live view adds connections the catalog misses, and marks ones the running node doesn't have.
- Topic names computed in ways the scanner can't follow are reported as a warning.
- ROS gives no way to watch service calls, so services never show as active. Actions show progress only.

- Replay recognises events by the log lines in `flow/replay.py` (`KNOWN_LINES`). If a node's wording changes, its event falls back to the raw warning, or disappears if it was only info.

## Tests

```bash
source /opt/ros/humble/setup.bash
python3 -B -m pytest -q tests          # starts test nodes on ROS domains 94 and 97
node --test tests/*.test.mjs           # needs Node 18+; only for this test
```
