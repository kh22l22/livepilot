"""화면을 계속 지켜보는 눈.

별도 스레드가 화면을 최대 60fps로 캡처하고 마지막 변화 시각을 기록한다. 덕분에 동작 뒤에 고정 시간을
기다리지 않고 화면이 멈춘 순간 바로 다음 판단으로 넘어갈 수 있다.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from . import win
from .words import t

log = logging.getLogger(__name__)

THUMB = (320, 180)
STUCK = 3.0  # 화면을 이만큼(초) 읽지 못했으면 캡처가 멈춘 것으로 본다
REST = 0.5  # 시킨 일이 없는 동안에는 이만큼(초)에 한 번만 찍는다
LINGER = 15.0  # 일이 끝나고 이만큼(초) 지나야 쉰다. 곧 이어서 시킬 때 방금까지의 화면 움직임을 알아야 한다
PATIENCE = 5.0  # 되살아나기를 이만큼(초) 기다려 보고, 안 되면 다른 방식으로 다시 이만큼 기다린다


@dataclass(frozen=True)
class Frame:
    seq: int
    at: float  # time.perf_counter()
    image: np.ndarray  # BGR, 원본 해상도


def fit(width: int, height: int, long_edge: int = 1280, short_edge: int = 800) -> tuple[int, int]:
    scale = min(1.0, long_edge / max(width, height), short_edge / min(width, height))
    return round(width * scale), round(height * scale)


def jpeg_block(image: np.ndarray, quality: int = 80) -> dict:
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError(t("화면 이미지를 JPEG로 만들지 못했습니다."))
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(data).decode()}}


class Screen:
    hidden: frozenset[str] = frozenset()  # 사용자가 가린 프로그램. 모델에게 가는 모든 그림에서 까맣게 칠한다
    _cover: np.ndarray | None = None
    _past: deque | None = None  # 조금 전의 화면들 (시각, 줄인 그림)
    _alive = float("inf")  # 화면을 마지막으로 읽은 때. 바뀐 것이 없었어도 센다
    _woke = _seen = 0.0  # 쉬다가 깨어난 때와, 마지막으로 읽은 화면을 읽기 시작한 때
    _rest_from = float("inf")
    _device = ""  # 보고 있는 모니터의 장치 이름

    def __init__(self, monitor: int | None = None, fps: int = 60):
        self.fps = fps
        self._open(monitor)
        self.size = fit(self.width, self.height)  # 모델이 보는 크기이자 모델 좌표계
        self._cond = threading.Condition()
        self._frame: Frame | None = None
        self._thumb: np.ndarray | None = None
        self.last_change = 0.0
        self._changes: deque[float] = deque(maxlen=240)
        self._raw: np.ndarray | None = None  # 가리기 전의 마지막 화면. 밖으로 내보내지 않는다
        self._recover = threading.Event()
        self._stop = threading.Event()
        self._busy = threading.Event()  # 꺼져 있으면 쉬엄쉬엄 찍는다
        self._busy.set()
        self._thread = threading.Thread(target=self._loop, args=(self._camera,), name="screen", daemon=True)

    # ------------------------------------------------------------ 캡처

    def _open(self, monitor: int | None) -> None:
        self._monitor, self._camera = monitor, None
        try:
            import dxcam

            self._camera = dxcam.create(output_idx=monitor, output_color="BGR")
            self._device = self._camera._output.devicename
            area = win.monitors()[self._device]
        except Exception as error:  # 원격 데스크톱 등 DXGI 복제가 안 되는 환경
            log.warning("DXGI 캡처를 쓸 수 없어 느린 방식으로 바꿉니다: %s", error)
            import mss

            self._camera = None
            with mss.mss() as grabber:
                box = grabber.monitors[(monitor or 0) + 1]
            area = box["left"], box["top"], box["left"] + box["width"], box["top"] + box["height"]
            self._device = next((name for name, each in win.monitors().items() if each == area), "")
        self._take(area)

    def _take(self, area: tuple[int, int, int, int]) -> None:
        self.left, self.top = area[:2]
        self.width, self.height = area[2] - area[0], area[3] - area[1]

    def _follow(self) -> None:
        """해상도나 모니터 배치가 바뀌었으면 누를 자리 계산도 맞춘다. 모델이 보는 크기(`size`)는 그대로 둔다."""
        area = win.monitors().get(self._device)
        if area and area != (self.left, self.top, self.left + self.width, self.top + self.height):
            log.info("모니터가 바뀌었습니다: %s", area)
            self._take(area)

    def start(self) -> "Screen":
        self._thread.start()
        deadline = time.perf_counter() + 5
        with self._cond:
            while self._frame is None:
                if not self._cond.wait(deadline - time.perf_counter()):
                    raise RuntimeError(t("화면을 캡처하지 못했습니다. 화면이 잠겨 있는지 확인하세요."))
        return self

    def rest(self, on: bool) -> None:
        """시킨 일이 없는 동안 PC에 짐이 되지 않게 드문드문 찍는다. 깨어나면 `frame`은 새로 찍은 화면부터 준다."""
        now = time.perf_counter()
        if on:
            self._rest_from = now + LINGER
            self._busy.clear()
        else:
            if now > self._rest_from:
                self._woke = now
            self._rest_from = float("inf")
            self._busy.set()

    def _breathe(self, seconds: float) -> None:
        if time.perf_counter() > self._rest_from:
            self._busy.wait(REST)
        else:
            time.sleep(seconds)

    def close(self) -> None:
        self._stop.set()
        self._busy.set()
        self._thread.join(timeout=2)
        if self._camera is not None and self._thread.name == "screen":  # 갇힌 캡처는 건드리면 이쪽도 갇힌다
            self._camera.release()

    def _awake(self) -> None:
        """캡처가 멈췄으면 되살아나기를 기다린다. 옛 그림을 지금 화면으로 알고 누르면 안 된다."""
        began = time.perf_counter()
        while (now := time.perf_counter()) - self._alive > STUCK:
            if now - began > PATIENCE and self._thread.name == "screen":  # 드라이버가 응답하지 않아 그 스레드가 갇혔다
                log.warning("화면 캡처가 응답하지 않아 느린 방식으로 이어 갑니다")
                self._thread = threading.Thread(target=self._loop, args=(None,), name="plain screen", daemon=True)
                self._thread.start()
            if now - began > 2 * PATIENCE:
                raise RuntimeError(t("화면을 읽지 못하고 있습니다. 화면이 잠겨 있지 않은지 확인하고 다시 시켜 주세요."))
            time.sleep(0.05)

    def _reopen(self, camera):
        """오류만 내는 캡처를 버리고 새로 연다."""
        try:
            camera.release()
        except Exception as error:
            log.info("캡처를 깨끗하게 닫지 못했습니다: %s", error)
        self._open(self._monitor)
        return self._camera

    def _loop(self, camera) -> None:
        """`camera`가 없으면 느린 방식(mss)으로 찍는다."""
        grabber, looked, failed = None, 0.0, 0
        while not self._stop.is_set():
            started = time.perf_counter()
            try:
                if started - looked > 1:
                    looked = started
                    self._follow()
                if camera is not None:
                    image = camera.grab()  # 화면이 그대로면 None
                    self._thread = threading.current_thread()  # 갇혀 있다 풀려났으면 다시 맡는다
                else:
                    if grabber is None:
                        import mss

                        grabber = mss.mss()
                    image = np.asarray(grabber.grab({"left": self.left, "top": self.top, "width": self.width,
                                                     "height": self.height}))[:, :, :3]
                    if self._thread is not threading.current_thread():
                        return
                failed = 0
                if image is not None:
                    if image.shape[:2] != (self.height, self.width):
                        self._follow()
                    self._raw = image
                elif self._recover.is_set():  # 가릴 창이 바뀌었으니 마지막 화면을 다시 칠한다
                    image = self._raw
                self._recover.clear()
                if image is not None and self.hidden:
                    image = self._covered(image)
            except Exception as error:
                log.warning("캡처 오류, 다시 시도합니다: %s", error)
                failed += 1
                if camera is not None and failed % 10 == 0:
                    camera = self._reopen(camera)
                time.sleep(0.2)
                continue
            if image is not None:
                self._publish(image, started)
            self._alive = time.perf_counter()
            with self._cond:
                self._seen = started
                self._cond.notify_all()
            self._breathe(0.002 if image is None else max(0.0, 1 / self.fps - (time.perf_counter() - started)))

    def hide(self, apps: set[str]) -> None:
        """이 프로그램들의 창을 모델이 보지 못하게 한다."""
        self.hidden, self._cover, self._past = frozenset(apps), None, None
        self._recover.set()

    def _covered(self, image: np.ndarray) -> np.ndarray:
        """가릴 창이 보이는 자리를 까맣게 칠한다. 앞에 다른 창이 덮고 있는 부분은 그대로 둔다."""
        cover = np.zeros(image.shape[:2], np.uint8)
        for window in reversed(win.windows()):  # 맨 뒤의 창부터 쌓는다
            if window.minimized:
                continue
            x0, y0, x1, y1 = window.rect
            corners = (x0 - self.left, y0 - self.top), (x1 - self.left - 1, y1 - self.top - 1)
            if window.app in self.hidden:
                cv2.rectangle(cover, *corners, 255, -1)
            elif window.solid:
                cv2.rectangle(cover, *corners, 0, -1)
        before, self._cover = self._cover, cover
        if before is not None and before.shape == cover.shape:  # 창이 움직이는 순간에도 새지 않게 바로 앞 화면에서 가린 자리까지 가린다
            cover = cv2.bitwise_or(cover, before)
        image = cv2.copyTo(image, cv2.bitwise_not(cover))
        count, _, stats, _ = cv2.connectedComponentsWithStats(cover[::8, ::8])
        for x, y, width, height, _area in stats[1:count] * 8:
            if width > 300 and height > 60:
                cv2.putText(image, "HIDDEN BY THE USER", (int(x) + 20, int(y) + 44), cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                            (150, 150, 150), 2, cv2.LINE_AA)
        return image

    def _publish(self, image: np.ndarray, at: float) -> None:
        thumb = cv2.cvtColor(cv2.resize(image, THUMB, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        # 커서 깜박임 정도는 변화로 치지 않는다.
        changed = self._thumb is None or np.count_nonzero(cv2.absdiff(thumb, self._thumb) > 10) >= 3
        with self._cond:
            if changed:
                self._thumb = thumb
                self.last_change = at
                self._changes.append(at)
            self._frame = Frame((self._frame.seq + 1) if self._frame else 1, at, image)
            self._cond.notify_all()
        past = self._past
        if past is None:
            past = self._past = deque(maxlen=60)
        if not past or changed and at - past[-1][0] > 0.16:  # 1초에 6장, 화면이 바뀔 때만
            past.append((at, cv2.resize(image, (640, round(640 * image.shape[0] / image.shape[1])),
                                        interpolation=cv2.INTER_AREA)))

    # ------------------------------------------------------------ 읽기

    @property
    def frame(self) -> Frame:
        assert self._frame is not None, t("start()를 먼저 부르세요.")
        if self._seen < self._woke:  # 쉬는 동안 찍은 옛 화면이다. 캡처가 갇혔을 때는 `_awake`가 맡는다
            with self._cond:
                self._cond.wait_for(lambda: self._seen >= self._woke, 1.0)
        return self._frame

    def next_frame(self, after: int, timeout: float) -> Frame | None:
        with self._cond:
            if not self._cond.wait_for(lambda: self._frame and self._frame.seq > after, timeout):
                return None
            return self._frame

    def changes(self, start: float, end: float) -> int:
        """이 구간에 화면이 바뀐 횟수. 동영상이나 카메라 화면이 떠 있는지 가늠한다."""
        with self._cond:
            return sum(start <= at <= end for at in self._changes)

    def settle(self, since: float, first: float = 0.15, quiet: float = 0.08, limit: float = 0.8,
               restless: bool = False) -> Frame:
        """`since` 뒤의 변화가 가라앉을 때까지 기다린다. 변화가 없으면 `first`초 만에 돌아온다.

        `restless`는 원래 계속 움직이는 화면이라는 뜻이다. 멈출 리 없으므로 `first`초만 기다린다."""
        self._awake()
        while True:
            now = time.perf_counter()
            reacted = self.last_change > since and not restless
            if now - since > limit or (now - self.last_change > quiet if reacted else now - since > first):
                return self.frame
            time.sleep(0.004)

    # ------------------------------------------------------------ 모델과 주고받는 형태

    def block(self, frame: Frame | None = None) -> dict:
        image = (frame or self.frame).image
        return jpeg_block(cv2.resize(image, self.size, interpolation=cv2.INTER_AREA))

    def crop(self, region: list[int], frame: Frame | None = None) -> np.ndarray:
        x0, y0 = self.to_local(region[:2])
        x1, y1 = self.to_local(region[2:], edge=True)
        if x1 - x0 < 1 or y1 - y0 < 1:
            raise ValueError(t("영역 {}이 비어 있습니다. [x0, y0, x1, y1] 순서로 주세요.", region))
        return (frame or self.frame).image[y0:y1, x0:x1]

    def past(self, region: list[int], since: float) -> list[tuple[float, np.ndarray]]:
        """`since` 뒤에 화면이 바뀐 순간들. 줄여 둔 그림이라 작은 글씨는 읽기 어렵다."""
        kept = list(self._past or ())
        first = max((n for n, (at, _) in enumerate(kept) if at <= since), default=0)
        across, down = 640 / self.size[0], (kept[0][1].shape[0] if kept else 360) / self.size[1]
        x0, y0, x1, y1 = region
        return [(at, image[int(y0 * down):max(int(y1 * down), int(y0 * down) + 1),
                           int(x0 * across):max(int(x1 * across), int(x0 * across) + 1)]) for at, image in kept[first:]]

    def zoom_block(self, region: list[int]) -> dict:
        part = self.crop(region)
        scale = min(self.size[0] / part.shape[1], self.size[1] / part.shape[0])
        size = max(1, round(part.shape[1] * scale)), max(1, round(part.shape[0] * scale))
        how = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
        return jpeg_block(cv2.resize(part, size, interpolation=how), quality=90)

    def to_local(self, point: list[int], edge: bool = False) -> tuple[int, int]:
        """모델 좌표를 이 모니터 안의 픽셀로 바꾼다. 범위를 벗어나면 끌어당기지 않고 거절한다."""
        x, y = point
        limit = 0 if edge else 1
        if not (0 <= x <= self.size[0] - limit and 0 <= y <= self.size[1] - limit):
            raise ValueError(f"[{x}, {y}] is outside the {self.size[0]}x{self.size[1]} screenshot")
        half = 0 if edge else 0.5  # 축소된 픽셀의 가운데를 누른다
        return int((x + half) * self.width / self.size[0]), int((y + half) * self.height / self.size[1])

    def to_desktop(self, point: list[int]) -> tuple[int, int]:
        x, y = self.to_local(point)
        return self.left + x, self.top + y

    def from_desktop(self, x: int, y: int) -> tuple[int, int]:
        return ((x - self.left) * self.size[0] // self.width, (y - self.top) * self.size[1] // self.height)
