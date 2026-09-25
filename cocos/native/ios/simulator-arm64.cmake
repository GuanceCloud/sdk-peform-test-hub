# Creator 3.8.8 supplies distinct iOS-device and Apple Silicon simulator
# archives. Override only this host's targets; never edit the shared engine.
if(CMAKE_OSX_SYSROOT MATCHES "iphonesimulator")
  get_property(_ft_imports DIRECTORY PROPERTY IMPORTED_TARGETS)
  foreach(_ft_target IN LISTS _ft_imports)
    foreach(_ft_property IMPORTED_LOCATION INTERFACE_INCLUDE_DIRECTORIES)
      get_target_property(_ft_value ${_ft_target} ${_ft_property})
      if(_ft_value AND _ft_value MATCHES "/external/ios/")
        string(REPLACE "/external/ios/" "/external/ios-m1-simulator/" _ft_value "${_ft_value}")
        # Creator also declares unused SpiderMonkey/PhysX targets. Missing
        # archives are diagnosed by the linker only if that feature is enabled.
        set_target_properties(${_ft_target} PROPERTIES ${_ft_property} "${_ft_value}")
      endif()
    endforeach()
  endforeach()
  # cc_ios_after_target defaults the simulator to Intel. This project opts into
  # the matching arm64 archive set after that macro has executed.
  set(CMAKE_XCODE_ATTRIBUTE_EXCLUDED_ARCHS[sdk=iphonesimulator*] "")
  set(CMAKE_XCODE_ATTRIBUTE_ARCHS[sdk=iphonesimulator*] "arm64")
  set(CMAKE_XCODE_ATTRIBUTE_VALID_ARCHS[sdk=iphonesimulator*] "arm64")
endif()
