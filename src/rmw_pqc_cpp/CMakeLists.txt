cmake_minimum_required(VERSION 3.18)
project(rmw_pqc_cpp CXX)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE RelWithDebInfo)
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_compile_options(-Wall -Wextra -Wshadow -fstack-protector-strong)
add_link_options(-Wl,-z,relro,-z,now)

find_package(ament_cmake REQUIRED)
find_package(rcutils REQUIRED)
find_package(rmw REQUIRED)
find_package(rmw_fastrtps_cpp REQUIRED)
find_package(ros2_pqc_fast REQUIRED)
find_package(rosidl_typesupport_introspection_c REQUIRED)
find_package(rosidl_typesupport_introspection_cpp REQUIRED)
find_package(yaml_cpp_vendor REQUIRED)
find_package(yaml-cpp REQUIRED)

# The library name must be the value of RMW_IMPLEMENTATION.
add_library(rmw_pqc_cpp SHARED src/rmw.cpp)
target_link_libraries(rmw_pqc_cpp PRIVATE
  rcutils::rcutils rmw::rmw ros2_pqc_fast::ros2_pqc_fast yaml-cpp ${CMAKE_DL_LIBS}
  rosidl_typesupport_introspection_c::rosidl_typesupport_introspection_c
  rosidl_typesupport_introspection_cpp::rosidl_typesupport_introspection_cpp)

install(TARGETS rmw_pqc_cpp LIBRARY DESTINATION lib)


ament_package()
