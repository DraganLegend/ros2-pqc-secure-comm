FROM pqc-fast-base
COPY src /ros2_ws/src
RUN source /opt/ros/humble/setup.bash && cd /ros2_ws && rm -rf build install log && colcon build --packages-up-to ros2_pqc_fast
