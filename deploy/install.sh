#!/usr/bin/env bash
# Build one commit of this repository as an overlay on a robot_driver install and make it the
# current release. Usage: deploy/install.sh <commit> <robot_driver install setup.bash>
# The web builds its pinned robot_interfaces (deps.repos) in the overlay; robot_driver supplies
# the model and the rest. The stack must use the same interface definitions (README, 版本).
# Does not touch systemd; restart the service afterwards.
set -euo pipefail

commit="${1:?commit to deploy}"
driver_setup="${2:?robot_driver install setup.bash}"
[[ "${commit}" =~ ^[0-9a-f]{40}$ ]] || { echo "commit must be a full 40-character SHA" >&2; exit 2; }

root="${HOME}/.local/share/robot-operator-web"
release="${root}/releases/${commit}"
repository="https://github.com/SevenovaHangzhou/robot_operator_web.git"

executable="${release}/install/lib/integ_operator_web/integ_operator_web"
if [[ ! -x "${executable}" ]]; then
  if [[ ! -d "${release}/src/robot_operator_web" ]]; then
    mkdir -p "${release}/src"
    git clone --quiet "${repository}" "${release}/src/robot_operator_web"
    git -C "${release}/src/robot_operator_web" checkout --quiet --detach "${commit}"
  fi
  vcs import "${release}/src" < "${release}/src/robot_operator_web/deps.repos"
  mkdir -p "${release}/runtime-src"
  vcs import "${release}/runtime-src" < "${release}/src/robot_operator_web/runtime.repos"
  python3 "${release}/src/robot_operator_web/tools/build_yomk.py" \
    --source "${release}/runtime-src/yomk_server_py" \
    --build "${release}/runtime-build" --prefix "${release}/runtime"
  touch "${release}/runtime-src/COLCON_IGNORE" "${release}/runtime-build/COLCON_IGNORE" "${release}/runtime/COLCON_IGNORE"
  (
    cd "${release}"
    set +u
    # shellcheck source=/dev/null
    source /opt/ros/humble/setup.bash
    # shellcheck source=/dev/null
    source "${driver_setup}"
    set -u
    export CMAKE_PREFIX_PATH="${release}/runtime:${CMAKE_PREFIX_PATH:-}"
    colcon build --merge-install --packages-up-to integ_operator_web --event-handlers console_cohesion+
  )
fi
ln -sfn "${release}" "${root}/current.new"
mv -T "${root}/current.new" "${root}/current"
echo "current -> ${release}"
