cmake_minimum_required(VERSION 3.18)
project(ros2_pqc_fast CXX)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE RelWithDebInfo)
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_compile_options(-Wall -Wextra -Wshadow -fstack-protector-strong)
add_link_options(-Wl,-z,relro,-z,now)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(rclcpp REQUIRED)
find_package(yaml_cpp_vendor REQUIRED)
find_package(yaml-cpp REQUIRED)
find_package(OpenSSL 3.0 REQUIRED)
find_package(liboqs REQUIRED)
find_package(Threads REQUIRED)

add_library(ros2_pqc_fast SHARED src/crypto.cpp src/one_time.cpp src/config.cpp src/ring.cpp src/sender.cpp src/receiver.cpp)
target_include_directories(ros2_pqc_fast PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include> $<INSTALL_INTERFACE:include>)
target_link_libraries(ros2_pqc_fast PUBLIC OpenSSL::Crypto PRIVATE OQS::oqs yaml-cpp Threads::Threads rt)

find_package(Python3 REQUIRED COMPONENTS Development.Module Interpreter)
Python3_add_library(_native MODULE WITH_SOABI src/python.cpp)
target_link_libraries(_native PRIVATE ros2_pqc_fast OQS::oqs)

add_executable(pqcf_bench bench/pqcf_bench.cpp)
target_link_libraries(pqcf_bench ros2_pqc_fast)
ament_target_dependencies(pqcf_bench rclcpp geometry_msgs)

add_executable(pqc_gateway src/gateway.cpp)
target_link_libraries(pqc_gateway ros2_pqc_fast)
ament_target_dependencies(pqc_gateway rclcpp geometry_msgs)

install(DIRECTORY include/ DESTINATION include)
install(TARGETS ros2_pqc_fast EXPORT export_ros2_pqc_fast LIBRARY DESTINATION lib)
install(DIRECTORY launch systemd DESTINATION share/${PROJECT_NAME})
install(TARGETS pqcf_bench pqc_gateway DESTINATION lib/${PROJECT_NAME})
ament_python_install_package(${PROJECT_NAME})
install(TARGETS _native DESTINATION ${PYTHON_INSTALL_DIR}/${PROJECT_NAME})
install(PROGRAMS scripts/pqc_setup bench/pqcf_bench.py DESTINATION lib/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(test_channel test/test_channel.py TIMEOUT 900)
  ament_add_pytest_test(test_one_time test/test_one_time.py)
  ament_add_pytest_test(test_environment test/test_environment.py)
endif()

# A new name on purpose: colcon prefers an old local_topics.dsv that an earlier build left in the install directory.
ament_environment_hooks("${CMAKE_CURRENT_SOURCE_DIR}/env-hooks/plain_topics.sh")

ament_export_targets(export_ros2_pqc_fast HAS_LIBRARY_TARGET)
ament_export_dependencies(OpenSSL rclcpp geometry_msgs)
ament_package()
