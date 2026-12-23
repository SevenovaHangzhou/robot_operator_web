cmake_minimum_required(VERSION 3.8)
project(integ_operator_web)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
ament_python_install_package(${PROJECT_NAME})
find_package(Python3 REQUIRED COMPONENTS Interpreter Development)
find_package(YomkServerPy 2.6.5 EXACT REQUIRED CONFIG)
# Export the matching Python runtime when this ROS overlay is sourced.
ament_environment_hooks(env/yomk_pythonpath.dsv.in)
find_package(pybind11 REQUIRED)
find_package(rclcpp REQUIRED)
find_package(robot_interfaces_rolling_client REQUIRED)
pybind11_add_module(_rolling_sender src/rolling_python.cpp)
target_compile_features(_rolling_sender PRIVATE cxx_std_17)
ament_target_dependencies(_rolling_sender PUBLIC rclcpp robot_interfaces_rolling_client)
ament_get_python_install_dir(python_install_dir)
install(TARGETS _rolling_sender LIBRARY DESTINATION ${python_install_dir}/${PROJECT_NAME})

install(PROGRAMS scripts/integ_operator_web DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY web config DESTINATION share/${PROJECT_NAME})
install(FILES README.md DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  foreach(test view_meshes console_runtime operation_results status_quality pose_identity received_batches sequence_preview head_results protocol teleop config server launcher chassis_connection web_csp_markup
          arm_trajectory arm_console mixed_joint_limits arm_vacuum_control arm_vacuum_speed ros_vacuum arm_page arm_experiments arm_authority arm_idle arm_ros_send arm_modes mode_service rolling_output rolling_capacity rolling_hold rolling_rejection jog_page cartesian_runtime cartesian_keyboard cartesian_diagnostics cartesian_page cartesian_speed cartesian_scope cartesian_reach head_console head_page status_page)
    ament_add_pytest_test(test_${test} test/test_${test}.py TIMEOUT 60
      APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}")
  endforeach()
  ament_add_pytest_test(test_command_publisher test/test_command_publisher.py TIMEOUT 60
    APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
    ENV "ROS_LOCALHOST_ONLY=1" "ROS_DOMAIN_ID=217")
  ament_add_pytest_test(test_status_feed_ros test/test_status_feed_ros.py TIMEOUT 60
    APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
    ENV "ROS_LOCALHOST_ONLY=1" "ROS_DOMAIN_ID=218")
  ament_add_pytest_test(test_rolling_binding test/test_rolling_binding.py TIMEOUT 60
    ENV "JOG_SENDER_EXTENSION=$<TARGET_FILE:_rolling_sender>"
      "ROS_LOCALHOST_ONLY=1" "ROS_DOMAIN_ID=219")
endif()

ament_package()
