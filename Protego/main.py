import os
from java import jclass, jint

ContextCompat = jclass("androidx.core.content.ContextCompat")
Intent = jclass("android.content.Intent")
ServiceInfo = jclass("android.content.pm.ServiceInfo")

ctx = jclass("org.anvlabs.anvpy.NewActivity").ctx
service = jclass("org.anvlabs.anvpy.PythonService")

intent = Intent(ctx, service)

service_type = (
    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
    | ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
)

intent.putExtra("flags", jint(service_type))
intent.putExtra("path", os.path.abspath(".") + "/service.py")
intent.putExtra("delay", jint(0))

ContextCompat.startForegroundService(ctx, intent)

from web import WebApp

app = None

def sayHello(val):
    print(f"Message from JS: {val}")

app = WebApp("index.html")
app.run()
# ctx.loadURL(os.path.abspath(".") + "/index.html")
