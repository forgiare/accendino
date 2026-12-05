cmake_minimum_required(VERSION 3.16)
project(acchello C)

include(GNUInstallDirs)
find_package(ZLIB REQUIRED)

add_library(hello SHARED hello.c)
set_target_properties(hello PROPERTIES VERSION 1.0.0 SOVERSION 1)
target_link_libraries(hello PRIVATE ZLIB::ZLIB)

add_executable(acchello main.c)
target_link_libraries(acchello PRIVATE hello)
set_target_properties(acchello PROPERTIES INSTALL_RPATH "${CMAKE_INSTALL_FULL_LIBDIR}")

install(TARGETS hello acchello)
install(FILES hello.h DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})
install(FILES acchello.conf DESTINATION ${CMAKE_INSTALL_SYSCONFDIR})
configure_file(hello.pc.in hello.pc @ONLY)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/hello.pc DESTINATION ${CMAKE_INSTALL_LIBDIR}/pkgconfig)
