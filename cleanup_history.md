   67  git mv analysis/ batch_scripts/
   68  git mv batch_scripts/analysis/ batch_scripts/flight_gnu_plotter
   69  git mv batch_scripts/autohotkey/ deprecated/
   70  git mv batch_scripts/autohotkey/*.bat deprecated/cmd_scripts/
   71  git mv batch_scripts/*.bat deprecated/cmd_scripts/
   72  git mv batch_scripts/update_profile.sh batch_scripts/streamdeck_updater/
   73  git mv configs/airmanager_db airmanager_panels/
   74  git mv configs/facetracknoir_profiles/ deprecated/config/
   75  git mv configs/nircmd_multimonitor/ deprecated/config/
   76  git mv configs/realops/ deprecated/config/
   77  git mv configs/simbrief_downloader/ deprecated/config/
   78  git mv configs/simhaptic/ deprecated/config/
   79  git mv configs/optimal_settings/ deprecated/config/
   80  git mv configs/x-organizer/ deprecated/config/
   81  git mv configs/addonmapping_2025-12-11.index deprecated/config/
   82  git mv configs/processlasso.json deprecated/config/
   83  git mv configs/simbrief_export_paths.png deprecated/config/
   84  git mv docs/weisair_logo/ deprecated/docs/
   85  git mv docs/xplane_env_setup.txt deprecated/docs/
   86  git mv devices/streamdeck/pilotsdeck_profilemanager/ deprecated/config/
   87  git mv devices/streamdeck/profiles/ devices/streamdeck/pilotsdeck_profiles
   88  git mv external_tools/ deprecated/
   89  git mv airmanager_panels/ airmanager/
   90  git mv airmanager_panels airmanager
   91  git mv junctions/airmanager*_instruments/ airmanager
   92  git mv junctions/airmanager_panels/ airmanager
   93  git mv airmanager/images/ airmanager/graphics
   94  git mv airmanager/images airmanager/graphics
   95  git mv junctions/PilotsDeckScripts/ deprecated/
   96  git rm junctions/PythonScripts/
   97  git rm -r junctions/PythonScripts/
   98  git mv junctions/streamdeck_icons/ devices/streamdeck/
   99  git mv junctions/Scripts/ FlywithLua_Scripts
  100  git mv junctions/preferences/ configs/
  101  git mv junctions/*.bat deprecated/cmd_scripts/
  102  git rm -r junctions
  103  git rm -r junctions/
  104  git rm -rf junctions/
  105  git rm -rf junctions
  106  git rm test.csv 
  107  git rm xplane_log.csv 
  108  git rm xplane_*
  109  rm Weisair.code-workspace
     67  git mv analysis/ batch_scripts/
   68  git mv batch_scripts/analysis/ batch_scripts/flight_gnu_plotter
   69  git mv batch_scripts/autohotkey/ deprecated/
   70  git mv batch_scripts/autohotkey/*.bat deprecated/cmd_scripts/
   71  git mv batch_scripts/*.bat deprecated/cmd_scripts/
   72  git mv batch_scripts/update_profile.sh batch_scripts/streamdeck_updater/
   73  git mv configs/airmanager_db airmanager_panels/
   74  git mv configs/facetracknoir_profiles/ deprecated/config/
   75  git mv configs/nircmd_multimonitor/ deprecated/config/
   76  git mv configs/realops/ deprecated/config/
   77  git mv configs/simbrief_downloader/ deprecated/config/
   78  git mv configs/simhaptic/ deprecated/config/
   79  git mv configs/optimal_settings/ deprecated/config/
   80  git mv configs/x-organizer/ deprecated/config/
   81  git mv configs/addonmapping_2025-12-11.index deprecated/config/
   82  git mv configs/processlasso.json deprecated/config/
   83  git mv configs/simbrief_export_paths.png deprecated/config/
   84  git mv docs/weisair_logo/ deprecated/docs/
   85  git mv docs/xplane_env_setup.txt deprecated/docs/
   86  git mv devices/streamdeck/pilotsdeck_profilemanager/ deprecated/config/
   87  git mv devices/streamdeck/profiles/ devices/streamdeck/pilotsdeck_profiles
   88  git mv external_tools/ deprecated/
   89  git mv airmanager_panels/ airmanager/
   90  git mv airmanager_panels airmanager
   91  git mv junctions/airmanager*_instruments/ airmanager
   92  git mv junctions/airmanager_panels/ airmanager
   93  git mv airmanager/images/ airmanager/graphics
   94  git mv airmanager/images airmanager/graphics
   95  git mv junctions/PilotsDeckScripts/ deprecated/
   96  git rm junctions/PythonScripts/
   97  git rm -r junctions/PythonScripts/
   98  git mv junctions/streamdeck_icons/ devices/streamdeck/
   99  git mv junctions/Scripts/ FlywithLua_Scripts
  100  git mv junctions/preferences/ configs/
  101  git mv junctions/*.bat deprecated/cmd_scripts/
  102  git rm -r junctions
  103  git rm -r junctions/
  104  git rm -rf junctions/
  105  git rm -rf junctions
  106  git rm test.csv 
  107  git rm xplane_log.csv 
  108  git rm xplane_*
  109  rm Weisair.code-workspace 
  110  history
  111  cd batch_scripts/LinuxXPDebrief/
  112  mkdir_scripts
  113  mkdir scripts
  114  cd ..
  115  git mv flight_gnu_plotter/ LinuxXPDebrief/scripts/
  116  git mv kmz_generator/ LinuxXPDebrief/scripts/
  117  git mv ApproachRunwayProfileExporter/ LinuxXPDebrief/scripts/
  118  mkdir LinuxXPLauncher/scripts
  119  git mv AIRAC_downloader/ LinuxXPLauncher/scripts/
  120  git mv RunwayProfileExporter/ LinuxXPDebrief/scripts/
  121  git mv udpLogger/ LinuxXPLauncher/scripts/
  122  git mv /home/stephan/dev/weisair/batch_scripts/LinuxXPLauncher/check_connected_devices.sh /home/stephan/dev/weisair/batch_scripts/LinuxXPLauncher/scripts/
  123  mv streamdeck_updater/ ../devices/streamdeck/
  124  mv ../devices/streamdeck/xplane-streamdeck-profiles/ ../devices/streamdeck/profiles/
  125  mv ../devices/streamdeck/pilotsdeck_profiles/ ../devices/streamdeck/profiles/
  126  mv LinuxXPDebrief/webapp/ ../
  127  cd ..
  128  rm performance_tests/*.dll
  129  rm performance_tests/cpu_tests/*.dll
  130  rm performance_tests/cpu_tests/license.txt 
  131  rm performance_tests/cpu_tests/prime.*
  132  rm performance_tests/cpu_tests/prime95.exe 
  133  rm performance_tests/cpu_tests/readme.txt 
  134  rm performance_tests/cpu_tests/*.txt
  135  mv performance_tests/xplane_fps_testautomation/ batch_scripts/
  136  mv performance_tests/ docs/
  137  mv FlywithLua_Scripts/ devices/instrument_panel/
  138  history