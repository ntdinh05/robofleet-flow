# RoboFleet signal flow

A local web page that shows the robot's ROS 2 nodes and the signals between them. It works out the graph from the code in `~/robofleet_ws`, and shows what is really running on top of it.

```bash
./run.sh            # then open http://localhost:8400
```

From another computer, forward the port first: `ssh -L 8400:localhost:8400 <user>@<robot>`.

It needs ROS 2 Humble and nothing else: no npm, no build and no internet.

## Using it

- **Point** at a node or signal to see what it does, where its code is, message type, rate and latest message. **Click** to keep it selected.
- **Moving dots** mean messages are arriving right now. Faster signals move faster.
- **Setup** picks which launch configuration to draw. **Watch** picks the running system: the robot (domain 0), or a simulation started with `scripts/sim.sh`.
- **Save a file** in the workspace and the page updates in a second or two, listing what changed. Launch files, Python and C++ nodes, configs and shell scripts all count, and no rebuild is needed. If the code has an error, the last good graph stays up with the error above it.

## What it does to the robot

It reads the workspace and never writes to it. Launch files are evaluated, but the nodes in them are never started. (A launch file is Python, so code at its top level does run.)

The live view only subscribes. It has no publishers on robot topics, uses best-effort delivery so it can't hold a publisher back, runs at low priority, and stops about 10 seconds after the last browser tab closes. The smoke tests refuse a domain that already has a node on it, so don't watch a domain before starting a test there.

## How it works

| File | Job |
|---|---|
| `flow/launches.py` | Lists the nodes a launch file or shell script would start, with parameters and renamed topics |
| `flow/source.py` | Reads Python and C++ source for publishers, subscribers, services, actions and descriptions |
| `flow/graph.py` | Joins those into one graph, and compares two graphs |
| `flow/live.py` | Listens to a running system |
| `flow/merge.py` | Marks nodes as running, missing or extra |
| `flow/server.py` | Web server and file watcher |
| `web/` | The page |

**Descriptions** come from the docstring (Python) or comment (C++) above the node's class. Nodes without one, and installed packages such as Nav2, are described in `catalog.json`. **Setups** are listed in `scenarios.json`; launch files not listed there appear under "Other launch files".

## Limits

- The interfaces of installed packages (Nav2, EKF, `twist_mux`, GPS driver) are written by hand in `catalog.json` from knowledge of Humble. The live view adds connections the catalog misses, and marks ones the running node doesn't have.
- Topic names computed in ways the scanner can't follow are reported as a warning.
- ROS gives no way to watch service calls, so services never show as active. Actions show progress only.

## Tests

```bash
source /opt/ros/humble/setup.bash
python3 -B -m pytest -q tests          # starts a test node on ROS domain 97
node --test tests/layout.test.mjs      # needs Node 18+; only for this test
```
