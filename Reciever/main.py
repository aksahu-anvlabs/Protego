from web import WebApp
import json 

app = None
alert = None
if os.path.exists("data.json"):
    alert = open("data.json").read()
else:
    alert = []
payload = json.dumps(alert)
def reload():
    global app
    app.exec(f"window.receiveAlertData({payload});")

app = WebApp("index.html")
app.run()
