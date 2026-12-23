cmake_minimum_required(VERSION 3.8)
project(integ_operator_web)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
ament_python_install_package(${PROJECT_NAME})
find_package(Python3 REQUIRED COMPONENTS Interpreter)
find_package(YomkServerPy 2.6.5 EXACT REQUIRED CONFIG)
# Export the matching Python runtime when this ROS overlay is sourced.
ament_environment_hooks(env/yomk_pythonpath.dsv.in)

install(PROGRAMS scripts/integ_operator_web DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY web config DESTINATION share/${PROJECT_NAME})
install(FILES README.md DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  foreach(test view_meshes console_runtime operation_results status_quality target_collision head_results protocol teleop config server launcher chassis_connection web_csp_markup
          arm_trajectory arm_console mixed_joint_limits arm_vacuum_control arm_vacuum_speed ros_vacuum arm_page arm_battery_keys arm_authority arm_idle standstill_group arm_ros_send arm_modes mode_service head_console head_page status_page)
    ament_add_pytest_test(test_${test} test/test_${test}.py TIMEOUT 60
      APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}")
  endforeach()
  ament_add_pytest_test(test_command_publisher test/test_command_publisher.py TIMEOUT 60
    APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
    ENV "ROS_LOCALHOST_ONLY=1" "ROS_DOMAIN_ID=217")
  ament_add_pytest_test(test_status_feed_ros test/test_status_feed_ros.py TIMEOUT 60
    APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
    ENV "ROS_LOCALHOST_ONLY=1" "ROS_DOMAIN_ID=218")
endif()

ament_package()
