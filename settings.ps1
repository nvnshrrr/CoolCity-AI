# CoolCity AI deploy settings. Edit these two lines, then run the scripts in order.

$Domain = "coolcity.orbool.com"   # the new subdomain for CoolCity AI
$Port   = 8765                    # private port the Python app listens on (127.0.0.1 only)

# Names this package creates. They are new and used only by CoolCity AI.
$TaskName = "CoolCity AI"         # Windows scheduled task that keeps the app running
$SiteName = "CoolCity AI"         # IIS website for the subdomain
$AppPool  = "CoolCityAI"          # IIS application pool for that website only
