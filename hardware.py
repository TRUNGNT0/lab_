import threading
import time

from config import (
    BUZZER_PIN,
    DENIED_BUZZ_SECONDS,
    DOOR_OPEN_SECONDS,
    GREEN_LED_PIN,
    RED_LED_PIN,
    SERVO_LEFT_LOCK_ANGLE,
    SERVO_LEFT_OPEN_ANGLE,
    SERVO_LEFT_PIN,
    SERVO_RIGHT_LOCK_ANGLE,
    SERVO_RIGHT_OPEN_ANGLE,
    SERVO_RIGHT_PIN,
    YELLOW_BUZZ_SECONDS,
    YELLOW_LED_PIN,
)
from state import STATE

LED_NAMES = ("green_led", "yellow_led", "red_led")

# name -> (pin, lock angle, open angle)
SERVOS = {
    "servo_left": (SERVO_LEFT_PIN, SERVO_LEFT_LOCK_ANGLE, SERVO_LEFT_OPEN_ANGLE),
    "servo_right": (SERVO_RIGHT_PIN, SERVO_RIGHT_LOCK_ANGLE, SERVO_RIGHT_OPEN_ANGLE),
}


class Hardware:
    """Green/yellow/red LEDs, buzzer and two door servos.

    granted     -> green LED on + both servos open the door
                   (left 90° -> 0°, right 90° -> 180°)
    ppe missing -> yellow LED + buzzer
    denied      -> red LED + buzzer
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.leds = {name: None for name in LED_NAMES}
        self.buzzer = None
        self.servos = {name: None for name in SERVOS}
        try:
            from gpiozero import AngularServo, Buzzer, LED

            self.leds = {
                "green_led": LED(GREEN_LED_PIN),
                "yellow_led": LED(YELLOW_LED_PIN),
                "red_led": LED(RED_LED_PIN),
            }
            self.buzzer = Buzzer(BUZZER_PIN)
            self.servos = {
                name: AngularServo(
                    pin,
                    min_angle=0,
                    max_angle=180,
                    min_pulse_width=0.0005,
                    max_pulse_width=0.0025,
                    initial_angle=None,
                )
                for name, (pin, _, _) in SERVOS.items()
            }
            self.mock = False
        except Exception as error:
            print(f"[HARDWARE] GPIO unavailable, using mock mode: {error}")
            self.mock = True

        STATE.set_system(hardware_mock=self.mock)
        self.all_off()
        self._door(open_=False)

    def _led(self, name: str, enabled: bool) -> None:
        led = self.leds[name]
        if led is not None:
            led.on() if enabled else led.off()
        STATE.set_device(name, on=enabled)

    def _buzzer(self, enabled: bool) -> None:
        if self.buzzer is not None:
            self.buzzer.on() if enabled else self.buzzer.off()
        STATE.set_device("buzzer", on=enabled)

    def _door(self, open_: bool) -> None:
        """Move both servos together to their open or locked angle."""
        moved = False
        for name, (_, lock_angle, open_angle) in SERVOS.items():
            angle = open_angle if open_ else lock_angle
            STATE.set_device(name, angle=angle, door="open" if open_ else "locked")
            servo = self.servos[name]
            if servo is None:
                print(f"[SERVO] {name} angle={angle}")
                continue
            servo.angle = angle
            moved = True
        if not moved:
            return
        time.sleep(0.7)
        # Stop sending pulses so the servos do not jitter while idle.
        for servo in self.servos.values():
            if servo is not None:
                servo.detach()

    def all_off(self) -> None:
        for name in LED_NAMES:
            self._led(name, False)
        self._buzzer(False)

    def access_granted(self) -> None:
        with self.lock:
            self.all_off()
            self._led("green_led", True)
            print("[HARDWARE] GREEN + door open")
            self._door(open_=True)
            time.sleep(DOOR_OPEN_SECONDS)
            self._door(open_=False)
            self._led("green_led", False)

    def ppe_missing(self) -> None:
        with self.lock:
            self.all_off()
            self._led("yellow_led", True)
            self._buzzer(True)
            print("[HARDWARE] YELLOW + buzzer")
            time.sleep(YELLOW_BUZZ_SECONDS)
            self._buzzer(False)
            self._led("yellow_led", False)

    def access_denied(self) -> None:
        with self.lock:
            self.all_off()
            self._led("red_led", True)
            self._buzzer(True)
            print("[HARDWARE] RED + buzzer")
            time.sleep(DENIED_BUZZ_SECONDS)
            self._buzzer(False)
            self._led("red_led", False)

    def close(self) -> None:
        with self.lock:
            self.all_off()
            self._door(open_=False)
        for device in (*self.leds.values(), self.buzzer, *self.servos.values()):
            if device is not None:
                device.close()
