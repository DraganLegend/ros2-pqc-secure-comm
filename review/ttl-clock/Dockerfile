# 在審查映像上加 libfaketime，並預先建置產品工作區。build context 是 repo 的 src/（唯讀使用）。
FROM ros2-pqc-review:humble
RUN apt-get update -o Acquire::Retries=2; apt-get install -y --no-install-recommends faketime
COPY . /ros2_ws/src/
RUN cd /ros2_ws && . /opt/ros/humble/setup.sh && colcon build
