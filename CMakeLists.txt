cmake_minimum_required(VERSION 3.22)
project(mirrorglass VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

enable_testing()

find_package(PkgConfig QUIET)
if(PkgConfig_FOUND)
    pkg_check_modules(SWSCALE IMPORTED_TARGET libswscale libavutil)
endif()

add_library(mirrorglass_common INTERFACE)
target_include_directories(mirrorglass_common INTERFACE ${CMAKE_CURRENT_SOURCE_DIR})
target_link_libraries(mirrorglass_common INTERFACE rt pthread)

add_executable(mirrorglass_compositor layer5_compositor/compositor.cpp)
target_link_libraries(mirrorglass_compositor PRIVATE mirrorglass_common)
if(SWSCALE_FOUND)
    target_compile_definitions(mirrorglass_compositor PRIVATE HAVE_LIBSWSCALE=1)
    target_link_libraries(mirrorglass_compositor PRIVATE PkgConfig::SWSCALE)
endif()

add_executable(test_shm_cpp tests/test_shm_cpp.cpp)
target_link_libraries(test_shm_cpp PRIVATE mirrorglass_common)
add_test(NAME test_shm_cpp COMMAND test_shm_cpp)

add_executable(test_compositor_cpp tests/test_compositor_cpp.cpp)
target_link_libraries(test_compositor_cpp PRIVATE mirrorglass_common)
if(SWSCALE_FOUND)
    target_compile_definitions(test_compositor_cpp PRIVATE HAVE_LIBSWSCALE=1)
    target_link_libraries(test_compositor_cpp PRIVATE PkgConfig::SWSCALE)
endif()
add_test(NAME test_compositor_cpp COMMAND test_compositor_cpp)

