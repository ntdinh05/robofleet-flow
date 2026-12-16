#!/usr/bin/env bash
# Start the signal-flow viewer, then open http://localhost:8400
#   ./run.sh [--ws ~/robofleet_ws] [--port 8400]
set -eo pipefail
cd "$(dirname "$(readlink -f "$0")")"
ws="$HOME/robofleet_ws"
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  [ "${args[i]}" = --ws ] && ws="${args[i+1]}"
done
# The robot's programs talk on this computer only. ROS's setup would switch that off if unset.
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-1}"
[ -f /opt/ros/humble/setup.bash ] || { echo "ROS 2 Humble not found in /opt/ros/humble" >&2; exit 1; }
source /opt/ros/humble/setup.bash
# The built workspace is only needed to decode custom message types.
[ -f "$ws/install/setup.bash" ] && source "$ws/install/setup.bash"
exec python3 -B -m flow.server "$@"
