cmake_minimum_required(VERSION 3.18)
project(ros2_pqc_tool NONE)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)

ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/pqc_fleet DESTINATION bin)
install(PROGRAMS scripts/pqc_fleet DESTINATION lib/${PROJECT_NAME})
ament_environment_hooks("${CMAKE_CURRENT_SOURCE_DIR}/env-hooks/secure_default.sh")

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(test_fleet test/test_fleet.py TIMEOUT 400)
endif()

ament_package()
