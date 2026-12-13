# StrawShield

An edge-AI robot that finds diseased strawberry leaves and cuts them off at the petiole.
A Raspberry Pi 5 runs a YOLOv8 model on the camera feed. When it finds an infected leaf, it turns
the bounding box into arm coordinates (inverse kinematics) and a 4-servo arm removes the leaf.
Flame, rain and light sensors keep the robot safe in the field. A web dashboard shows everything
live and gives you full manual control.

Capstone project, Maadi STEM School for Girls, Grade 12, group 11313 (2026/2027).

```
camera ──► YOLOv8 (Pi 5) ──► infected leaf? ──► box centre (Xc, Yc) ──► IK ──► PCA9685 ──► arm cuts petiole
   ▲                                                                                          │
   └──────── L298N drives the car one step down the row ◄──── patrol loop ◄──────────────────┘
flame ► emergency stop     rain ► pause patrol     low light ► warning (accuracy < 400 lux)
```

## What's in the repo

| Path | What it is |
|---|---|
| `upload_to_board.bat` | Copies the code and AI model to the Pi, installs everything on first run, restarts the robot |
| `start_system.bat` | Starts the robot on the Pi and opens the dashboard (`sim`, `stop` and `logs` options too) |
| `board.cfg` | The Pi's user name, address and port, used by both `.bat` files |
| `pi/` | Robot software (Python): hardware drivers, AI, control logic, web API |
| `pi/config.yaml` | Every pin, servo limit, arm length, AI setting and patrol timing |
| `pi/models/` | The YOLO model the robot loads |
| `web/` | The dashboard (plain HTML/CSS/JS). The Pi serves it, and it can also be hosted on Vercel |
| `pi/tests/` | Automated tests that run on any PC with simulated hardware |

## Hardware and wiring

All GPIO numbers are BCM. Every pin can be changed in `pi/config.yaml`.

| Part | Connection |
|---|---|
| Camera Module 2 | CSI ribbon cable to the Pi 5 camera port (CAM/DISP 0) |
| L298N, left wheel pair (channel A) | ENA → GPIO12, IN1 → GPIO5, IN2 → GPIO6 |
| L298N, right wheel pair (channel B) | ENB → GPIO13, IN3 → GPIO19, IN4 → GPIO26 |
| L298N power | 2 × 3.7 V Li-ion (7.4 V) → 12V terminal. **L298N GND must join the Pi GND.** Remove the ENA/ENB jumpers |
| PCA9685 | SDA → GPIO2 (pin 3), SCL → GPIO3 (pin 5), VCC → 3.3 V, GND → GND |
| PCA9685 servo channels | 0 base, 1 shoulder, 2 elbow, 3 cutter |
| PCA9685 V+ (servo power) | **Separate 5–6 V supply** (≥ 2 A). Never power 4 servos from the Pi's 5 V pin |
| KY-026 flame DO | GPIO17 |
| YL-83 / FC-37 rain DO | GPIO27 |
| LDR / LM393 DO | GPIO22 |
| Sensor modules VCC | 3.3 V (so their outputs are safe for the Pi's 3.3 V inputs) |

The Pi 5 has no analog inputs, so the sensors use their digital `DO` pin. Turn the blue
potentiometer on each board to set its trigger level (the poster's calibration step). If a sensor
reads backwards, flip its `active_high` value in `config.yaml`. Check against the LED on the board.

> The poster lists an HC-05/HC-06 Bluetooth module, but it isn't in the materials list and the poster
> says results go to the farm owner over Wi-Fi. This version uses Wi-Fi (the dashboard).

## First-time setup

1. **Flash the Pi.** Use Raspberry Pi Imager → Raspberry Pi OS (64-bit). In the settings, set the hostname
   (`raspberrypi`), user name and password, and Wi-Fi, and **enable SSH**.
2. **Edit `board.cfg`** on your PC if your user name or hostname is different:
   ```
   PI_USER=pi
   PI_HOST=raspberrypi.local
   ```
3. **Double-click `upload_to_board.bat`.** It asks for the Pi password, then the first time it
   installs system packages, enables I2C, creates the Python environment, checks for the PCA9685 and the
   camera, and installs the `strawshield` service, which starts on boot. This takes 5–15 minutes.
   **Reboot the Pi once** after the first install.
4. **Double-click `start_system.bat`.** The dashboard opens at `http://raspberrypi.local:8000`.

After any code or config change, run `upload_to_board.bat` again. It takes seconds after the first time.
Use `upload_to_board.bat full` to re-run the full installer.

Tip: to stop typing the password, run this once in PowerShell, then copy the key to the Pi:
`ssh-keygen` then `type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh pi@raspberrypi.local "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"`

### `start_system.bat` options

| Command | What it does |
|---|---|
| `start_system.bat` | Restart the robot on the Pi and open the dashboard |
| `start_system.bat stop` | Stop the robot |
| `start_system.bat logs` | Watch the robot's live log |
| `start_system.bat sim` | Run the whole system on this PC with simulated hardware (needs Python 3.10+) |

## The AI model

`config.yaml → vision.model` points to the model file in `pi/models/`.

> **Important:** the `yolov8n.pt` in this repo is the standard COCO model (person, car, cup and so on).
> It has **no strawberry disease classes**, so the robot detects objects but never cuts. The dashboard
> warns about this. To use the trained model from the poster (Roboflow, about 4,000 images, 89%):
> 1. Export it from Roboflow / Ultralytics as a YOLOv8 PyTorch `best.pt`.
> 2. Copy it to `pi/models/best.pt` and set `model: models/best.pt` in `pi/config.yaml`.
> 3. Make sure its class names are listed in `vision.target_classes`. Matching ignores case, spaces and
>    punctuation, so `Angular-Leafspot` matches `Angular Leafspot`. Add the healthy class name to `healthy_classes`.
> 4. Run `upload_to_board.bat`.

For faster inference on the Pi 5 you can export to NCNN on the Pi
(`yolo export model=models/best.pt format=ncnn`) and point `vision.model` at the `best_ncnn_model` folder.

## How the robot behaves

**Auto patrol** (the poster's logic):
1. Drive forward one step (`auto.step_seconds`), stop and let the camera settle.
2. Run the model on fresh frames. Keep detections whose class is a disease and whose box is big enough.
3. Keep only leaves the arm can reach: inside the central `reach_window` and solvable by inverse kinematics.
4. For the most confident one: box centre `Xc = (Xmin+Xmax)/2`, `Yc = (Ymin+Ymax)/2`, then the camera
   field of view and working distance give yaw, reach and height. The 2-link IK
   (`X = L1·cosθ1 + L2·cos(θ1+θ2)`, `Y = L1·sinθ1 + L2·sin(θ1+θ2)`) gives the shoulder and elbow angles.
5. Open the cutter, rotate the base, reach, close (cut), return to the scan pose. Detection time and
   detect-to-cut time are recorded, as in the poster's tables 2 and 3.
6. Repeat, up to `max_cuts_per_stop` leaves per stop, then move on.

Servo moves are interpolated (`step_degrees`, `step_delay`) to keep torque peaks and jitter low.

**Safety**
- **Flame** → motors and arm stop at once, the robot switches to manual, and a fire alarm stays on until
  the flame is gone *and* you clear it on the dashboard.
- **Rain** → auto patrol pauses until it's dry (protects the electronics).
- **Low light** → warning, because accuracy drops below about 400 lux (poster table 5). Set
  `sensors.dark_pauses_auto: true` to pause instead.
- **Emergency stop** button on the dashboard halts everything.
- **Dead-man drive:** in manual mode the car stops by itself 0.7 s after the dashboard stops sending
  commands, for example if the Wi-Fi drops.

## Calibrating the arm

Measure your arm and update `kinematics` in `config.yaml`: `link1` (shoulder→elbow), `link2`
(elbow→cutter tip), `shoulder_height`, `camera_height` and `target_distance` (the poster's optimum is 0.10–0.15 m).
Then, in manual mode on the dashboard:
1. Move each slider and note the safe range. Set `min`/`max` per servo so the arm never hits the car.
2. Put a leaf in the centre of the camera view and click **Remove** on it. If the arm overshoots or
   undershoots, adjust `shoulder_offset` / `elbow_offset` (and `*_direction` if a joint moves the wrong way).
3. Set `poses.home`, `poses.scan` and `poses.rest` to angles that keep the centre of mass over the car
   (the poster's tipping fix).

## Dashboard

- Served by the Pi at `http://<pi>:8000`, so nothing extra is needed on your network.
- Live camera with AI boxes (red = infected, green = healthy) and the arm's target.
- Field conditions, drive pad (hold the buttons or use W A S D), arm sliders and poses, auto patrol, E-stop.
- Session numbers: leaves removed, detection time, detect-to-cut time, cuts per disease, Pi temperature.
- With no robot, it offers an in-browser **demo** (`?demo` in the URL) that simulates the whole system.

### Hosting the dashboard online (Vercel)

The `web/` folder is a static site (`vercel.json` points Vercel at it). An online page is served over
HTTPS, so browsers will only let it talk to the robot through an **HTTPS** address. Expose the Pi with a
tunnel, for example on the Pi:
```bash
sudo apt install cloudflared        # or download from Cloudflare
cloudflared tunnel --url http://localhost:8000
```
Then open the Vercel page, click the settings (gear) button and paste the `https://…trycloudflare.com` address.
**Before you expose the robot, set `server.api_token` in `config.yaml`** and enter the same token in the
dashboard. Without a token, anyone with the link could drive it.

## API

| Method | Path | Body |
|---|---|---|
| GET | `/api/status?since=<eventId>` | Full telemetry and new events |
| GET | `/api/video.mjpg` | Live annotated video (MJPEG) |
| GET | `/api/snapshot.jpg` | One annotated frame (`?raw` for no boxes) |
| POST | `/api/drive` | `{"action": "forward|backward|left|right|stop", "speed": 0.6}` |
| POST | `/api/arm/servo` | `{"joint": "base|shoulder|elbow|cutter", "angle": 90}` |
| POST | `/api/arm/pose` | `{"name": "home|scan|rest"}` |
| POST | `/api/arm/cutter` | `{"action": "open|close"}` |
| POST | `/api/arm/cut` | `{}` for the best infected leaf, or `{"index": n}` |
| POST | `/api/mode` | `{"mode": "manual|auto"}` |
| POST | `/api/estop` | `{"engaged": true|false}` |
| POST | `/api/alarm/reset` | Clear the fire alarm once the flame is gone |
| POST | `/api/ai` | `{"enabled": true, "confidence": 0.45}` |
| POST | `/api/sim/sensors` | Simulation only: `{"flame": true, "rain": false, "dark": false}` |

When `server.api_token` is set, POST requests need the header `X-API-Token: <token>`.

## Running the tests

```bash
cd pi
python -m pip install -r requirements-sim.txt      # add "ultralytics" to also test the real model
python -m unittest discover -s tests -v
```
The tests cover the kinematics, class matching, real YOLO inference (when Ultralytics is installed),
E-stop, the flame latch, the rain pause, the dead-man stop, manual and automatic cutting in the simulator,
and every API endpoint.

## Troubleshooting

| Problem | Fix |
|---|---|
| `PCA9685 not found` | Check SDA/SCL wiring, then `sudo raspi-config` → Interface → I2C → enable, reboot, `i2cdetect -y 1` should show `40` |
| `no camera detected` | Reseat the ribbon cable (contacts facing the right way), then `rpicam-hello --list-cameras` |
| Servos twitch or the Pi reboots when the arm moves | Servos need their own 5–6 V supply on PCA9685 V+, with GND shared |
| A wheel spins backwards | Set `invert_left` / `invert_right`, or swap that motor's two wires |
| A sensor reads backwards | Flip its `active_high` in `config.yaml` |
| Robot never cuts | Load the disease model (see "The AI model"), lower `vision.confidence`, check `target_classes` |
| Service logs | `start_system.bat logs` |
