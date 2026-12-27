cmake_minimum_required(VERSION 3.24)
project(automation_capture_host_dxgi_gpu LANGUAGES CXX)

if(NOT WIN32)
  message(FATAL_ERROR "automation_capture_host_dxgi_gpu is Windows-only")
endif()

add_executable(automation_capture_host_dxgi_gpu
  main.cpp
  ../gpu_observer_core/gpu_color_observer_core.cpp
)
target_include_directories(automation_capture_host_dxgi_gpu PRIVATE
  ../gpu_observer_core
)
target_compile_features(automation_capture_host_dxgi_gpu PRIVATE cxx_std_20)
target_compile_definitions(automation_capture_host_dxgi_gpu PRIVATE
  UNICODE
  _UNICODE
  WIN32_LEAN_AND_MEAN
  NOMINMAX
)
target_compile_options(automation_capture_host_dxgi_gpu PRIVATE
  $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive- /EHsc /utf-8>
)
target_link_libraries(automation_capture_host_dxgi_gpu PRIVATE
  d3d11
  d3dcompiler
  dxgi
  windowsapp
  runtimeobject
  ole32
)

set_target_properties(automation_capture_host_dxgi_gpu PROPERTIES
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/bin"
  RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_CURRENT_SOURCE_DIR}/bin/Debug"
  RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_CURRENT_SOURCE_DIR}/bin/Release"
  RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${CMAKE_CURRENT_SOURCE_DIR}/bin/RelWithDebInfo"
)
