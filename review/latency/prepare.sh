# 於容器內 source：把唯讀的 /src 複製到容器內建置，金鑰只存在容器內。
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws
source /opt/ros/humble/setup.bash
export PYTHONWARNINGS=ignore
colcon build --symlink-install >/tmp/build.log 2>&1 || { tail -20 /tmp/build.log; exit 1; }
source install/setup.bash
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite >/dev/null 2>&1
