# Study Climate

스터디룸 4곳 × 2높이(1.1 m, 2.0 m)에 SCD41 센서를 달고, 온도·습도·CO₂를 실시간으로 받아 방 전체를 3D로 보여주는 프로젝트.
EC4218 기초시각화 · 팀 김창완, 임상민, 김두영 · 기획서: [docs/StudyClimate_Idea_KO.pdf](docs/StudyClimate_Idea_KO.pdf)

<img src="docs/img/blender_fog.png" width="720" alt="Blender 실시간 안개 화면 (가짜 데이터)">

<sub>Blender 실시간 화면. `sample/`의 가짜 데이터로 렌더. 오른쪽(냉난방기 쪽)이 따뜻하고 왼쪽이 차가운 상태.</sub>

## 지금 상태 (2026-11-12)

| 부분 | 상태 |
|---|---|
| ESP32 4대 등록 (FoV-1~4) | 완료. MAC으로 이름이 자동으로 정해짐 |
| SCD41 펌웨어 (5초 주기, BLE) | **FoV-4만 업로드됨.** FoV-1~3은 등록용 옛 펌웨어라 다시 올려야 함 |
| 센서 연결 | FoV-4의 1.1 m 자리(SDA 21, SCL 22)에 1개. 실제 값 수신 확인 |
| Mac 수신 → CSV | 동작 확인 (`receive.py`) |
| 웹 대시보드 | 동작 확인 (`dashboard.py`) |
| Blender 실시간 안개 | 실제 센서 값으로 동작 확인 (`blender_live.py`) |
| ParaView 분석 출력 | 가짜 데이터로 확인 (`process.py`) |
| 방 스캔 (Polycam) | 정리 완료. 지금 Blender는 단순한 방(평면 벽 + 책상)으로 표시 |
| **보드 위치** | **미정.** `config.json`의 보드 x, y는 임시값 |
| **목표 온습도** | **미정.** 23 °C, 50 %RH는 임시값 |

## 구조

```
SCD41 ×2 ─I2C─ ESP32 (FoV-n) ──BLE, 5초──► Mac
                                            receive.py ─► data/raw_*.csv
                                                            ├─► dashboard.py   웹 그래프 (localhost:8000)
                                                            ├─► blender_live.py 3D 안개, 실시간
                                                            └─► process.py     정리표 + ParaView 파일 (out/)
```

## 빠른 시작

macOS에서 확인했다. 아래는 저장소 폴더 안에서 실행한다.

```bash
# 1. Python 환경 (한 번만)
python3 -m venv .venv
.venv/bin/pip install --upgrade pip      # macOS 기본 Python의 pip는 오래돼서 bleak 설치가 실패함
.venv/bin/pip install -r requirements.txt

# 2. 보드 수신 (터미널 1) - Ctrl+C로 종료
.venv/bin/python receive.py

# 3-a. 웹 대시보드 (터미널 2) -> 브라우저에서 http://localhost:8000
.venv/bin/python dashboard.py

# 3-b. Blender 실시간 안개 (터미널 2) -> 3D 화면 오른쪽 "Study Climate" 탭
/Applications/Blender.app/Contents/MacOS/Blender --python blender_live.py

# 4. 측정이 끝난 뒤 정리 + ParaView 파일
.venv/bin/python process.py
```

처음 실행하면 macOS가 터미널(또는 VS Code)의 Bluetooth 접근 허용을 묻는다. 허용해야 `receive.py`가 보드를 찾는다.

**센서 없이 해보기**: `sample/raw_sample.csv`는 1시간짜리 가짜 데이터다(센서 7개, FoV-4의 2.0 m 없음, FoV-2가 10분 끊김). 2~4단계에 `--data sample`을 붙이면 된다.

```bash
.venv/bin/python dashboard.py --data sample        # 과거 데이터라 범위에서 "전체"를 눌러야 보인다
/Applications/Blender.app/Contents/MacOS/Blender --python blender_live.py -- --data sample
.venv/bin/python process.py sample/raw_sample.csv
```

## 화면

| 웹 대시보드 | ParaView (1.1 m, 2.0 m 단면) |
|---|---|
| <img src="docs/img/dashboard.png" width="380" alt="웹 대시보드"> | <img src="docs/img/paraview_slices.png" width="380" alt="ParaView 단면"> |

<sub>둘 다 가짜 데이터. 대시보드의 "끊김"은 저장된 파일을 띄워서 생긴 표시다.</sub>

## 파일

| 파일 | 하는 일 |
|---|---|
| `firmware/firmware.ino` | ESP32 펌웨어. SCD41 2개를 5초마다 읽어 BLE로 JSON 한 줄 전송. 4대 모두 같은 펌웨어 |
| `firmware/sketch.yaml` | arduino-cli 보드 종류와 포트 |
| `receive.py` | 모든 `FoV-*` 보드에 동시에 BLE 연결, `data/raw_<시각>.csv`에 저장 |
| `dashboard.py`, `dashboard.html` | 웹 대시보드. CSV를 읽어 5초마다 갱신. `vendor/`의 uPlot 사용(인터넷 불필요) |
| `blender_live.py` | Blender에서 방 + 안개(OpenVDB) + 센서 공. 5초마다 새 값, 그 사이는 부드럽게 전환 |
| `process.py` | 측정 후 정리. 표(`summary`, `gradient`, `readings`)와 ParaView 파일(`field.pvd`) 생성 |
| `scan_fix.py` | Polycam 스캔 정리(수평, 방향, 방 밖 제거, 원점). 방 크기와 책상 위치 측정에 사용 |
| `config.json` | 방 크기, 보드 위치, 높이, 책상, 보간 방식, 목표 온습도 |
| `scan/raw_2026-11-10.glb` | Polycam 원본 스캔 |
| `scan/room_clean.glb` | `scan_fix.py` 결과 |
| `sample/raw_sample.csv` | 센서 없이 돌려보는 가짜 데이터 1시간 |

`data/`(측정 원본)와 `out/`(생성 파일)은 저장소에 올리지 않는다.

<details>
<summary><b>개발 환경 (버전)</b></summary>

| 도구 | 확인한 버전 | 설치 |
|---|---|---|
| macOS | Darwin 25.6 | |
| arduino-cli | 1.5.1 | `brew install arduino-cli` |
| ESP32 Arduino core | 3.3.12 | 아래 명령 |
| Python | 3.9.6 | macOS 기본 `python3` |
| Python 패키지 | `requirements.txt` | bleak 1.1.1, pyserial 3.5, numpy 2.0.2, scipy 1.13.1 |
| Blender | 5.2.1 LTS | numpy, openvdb가 Blender 안에 들어 있어서 따로 설치할 것 없음 |
| ParaView | 6.2.0-RC1 | `field.pvd` 열기용 |
| 보드 | ESP32-D0WD-V3 (ESP32 DevKit) | |

```bash
arduino-cli core update-index
arduino-cli core install esp32:esp32@3.3.12
```

Windows, Linux는 확인하지 않았다. bleak은 둘 다 지원하지만 Blender 경로와 시리얼 포트 이름이 다르다.

</details>

<details>
<summary><b>하드웨어 배선과 보드 목록</b></summary>

SCD41은 I2C 주소가 0x62로 고정이라 한 버스에 하나만 달 수 있다. 그래서 높이마다 버스를 나눴다.

| 자리 | SDA | SCL | 전원 |
|---|---|---|---|
| `lo` (1.1 m) | GPIO 21 | GPIO 22 | 3V3, GND |
| `hi` (2.0 m) | GPIO 32 | GPIO 33 | 3V3, GND |

| 이름 | MAC | 펌웨어 | 센서 |
|---|---|---|---|
| FoV-1 | 20:50:0D:F0:D9:6C | 옛 버전 (다시 올려야 함) | 없음 |
| FoV-2 | 1C:8F:57:39:6E:D0 | 옛 버전 (다시 올려야 함) | 없음 |
| FoV-3 | B0:3F:D3:64:21:38 | 옛 버전 (다시 올려야 함) | 없음 |
| FoV-4 | 1C:8F:57:39:5E:34 | SCD41 펌웨어 | `lo` 1개 |

보드에는 번호 스티커를 붙인다. 겉모습이 같아서 스티커가 없으면 구분할 수 없다.

- 센서가 없거나 읽기에 실패하면 그 자리는 `null`로 보낸다. 센서를 나중에 꽂아도 펌웨어가 측정을 자동으로 시작한다.
- SCD41은 켜진 뒤 첫 값까지 5초가 걸려서 첫 줄은 `null`이다.
- 센서를 ESP32에 바짝 붙이면 보드 열 때문에 온도가 높게 나온다. 선으로 조금 떨어뜨린다.

</details>

<details>
<summary><b>펌웨어 올리기, 새 보드 등록</b></summary>

```bash
ls /dev/cu.usb*                        # 포트 확인 (예: /dev/cu.usbserial-310)
arduino-cli compile --upload firmware -p /dev/cu.usbserial-310
```

`firmware/sketch.yaml`의 `default_port`가 맞으면 `-p`는 빼도 된다. 데이터 전송이 되는 USB 케이블을 써야 한다. 충전 전용 케이블은 포트가 안 잡힌다.

시리얼로 값 확인:

```bash
.venv/bin/python -c "
import serial; s = serial.Serial('/dev/cu.usbserial-310', 115200, timeout=1)
while True: print(s.readline().decode(errors='replace').strip())"
```

새 보드를 등록할 때:

```bash
ET=$(ls -d ~/Library/Arduino15/packages/esp32/tools/esptool_py/*/ | tail -1)
"$ET/esptool" --port /dev/cu.usbserial-310 read-mac
```

나온 MAC을 대문자로 `firmware/firmware.ino`의 `MACS[]`에 넣고 업로드한다. 표에 없는 보드는 `FoV-<MAC 끝 4자리>`로 나온다.

</details>

<details>
<summary><b>config.json</b></summary>

| 키 | 뜻 |
|---|---|
| `room` | 방 크기 (m). 모서리가 0,0,0, x가 긴 쪽(가로), z가 위 |
| `heights` | `lo`, `hi` 센서 높이 (m) |
| `boards` | 보드별 위치 이름과 x, y (m). **지금은 임시값** |
| `table` | 책상 범위와 높이 (m). 스캔에서 측정 |
| `scan` | 이 키를 넣으면(`"scan/room_clean.glb"`) Blender가 단순한 방 대신 스캔을 보여준다 |
| `step_s` | `process.py`가 묶는 시간 간격 (초) |
| `grid_m` | ParaView 격자 간격 (m) |
| `method`, `idw_power` | 보간 방식 (`idw` 또는 `rbf`) |
| `target` | 목표 온도·습도, 응답 시간 판정 폭. **지금은 임시값** |

방 크기는 스캔 기준이다. 줄자로 잰 값(4.5 × 2.9 × 2.9 m)과 세로·높이가 다르다(스캔 3.20 m, 2.99 m). 가로는 둘이 같아서 스캔 배율은 맞다고 봤다.

</details>

<details>
<summary><b>Blender 화면 조작</b></summary>

- 오른쪽 "Study Climate" 탭(안 보이면 3D 화면에서 `N`): 온도/습도/CO₂, 정지·시작, 범위 고정·자동, 센서별 현재값.
- 범위 고정: 온도 20~30 °C, 습도 30~70 %, CO₂ 400~2000 ppm. 센서가 1개일 때도 시간 변화가 색으로 보인다.
- 범위 자동: 지금 센서들의 최저~최고. 센서가 여러 개일 때 작은 차이가 보인다.
- 안개 진하기: 센서 근처는 진하고 멀수록 옅다(추정을 덜 믿을 곳).
- 왼쪽 아래 색 범례.
- 다른 데이터 폴더: `Blender --python blender_live.py -- --data <폴더>`

</details>

<details>
<summary><b>측정 후 정리 (process.py)</b></summary>

```bash
.venv/bin/python process.py                       # data/raw_*.csv 전부
.venv/bin/python process.py data/raw_xxx.csv --event 2026-11-10T15:00   # 냉난방기 켠 시각 기준 응답 시간
.venv/bin/python process.py data/raw_coloc.csv --calib                  # 센서 보정
```

`out/`에 생기는 것:

| 파일 | 내용 | 기획서 질문 |
|---|---|---|
| `summary.csv` | 센서별 평균·최소·최대, 최근값, 목표와 차이, 보간 오차, 응답 시간 | Q1, Q3, Q4, Q5 |
| `gradient.csv` | 높이에 따른 온도 차이 (°C/m) | Q2 |
| `readings.csv` | 프레임 × 센서 정리표 (좌표 포함) | Q1 |
| `points/points_NNNN.csv` | 프레임별 센서 점. ParaView에서 시계열로 열린다 | |
| `field.pvd`, `field/*.vti` | 보간한 T, RH, Td(이슬점), CO₂ + 가장 가까운 센서까지 거리 `dist` | 단면, 볼륨 |

보정: 8개 센서를 한곳에 모아 30분 이상 잰 파일로 `--calib`을 실행하면 센서별 편차가 `offsets.json`에 저장되고, 이후 정리할 때마다 자동으로 빠진다.

ParaView: `File > Open > out/field.pvd` → `Slice`(법선 Z, 높이 1.1 또는 2.0) → 색 `T`, 프리셋 `Cool to Warm`.

</details>

<details>
<summary><b>방 스캔 다시 정리하기</b></summary>

```bash
/Applications/Blender.app/Contents/MacOS/Blender -b --python scan_fix.py -- scan/raw_2026-11-10.glb
```

마지막 줄에 측정한 방 크기가 JSON으로 나온다. 이 값을 `config.json`의 `room`에 넣는다.

<img src="docs/img/scan_cleaned.png" width="480" alt="정리한 스캔">

하는 일: 바닥 수평(0.7° 보정), 벽을 x·y축에 맞춤(86.25° 회전), 방 밖 제거(유리벽 너머로 찍힌 것), 0.01 m² 미만 부스러기 제거, 모서리를 원점으로, 구멍 뒤에 단색 판 추가.

</details>

<details>
<summary><b>검사</b></summary>

```bash
.venv/bin/python receive.py --test     # BLE 조각 이어붙이기, null 처리
.venv/bin/python process.py --test     # 이슬점, 보정, 기울기, 보간 오차, ParaView 파일
.venv/bin/python dashboard.py --test   # CSV 이어 읽기 (쓰다 만 줄 무시)
/Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup --python blender_live.py -- --data sample --check /tmp/check.png
```

</details>

<details>
<summary><b>알아둘 문제와 해결</b></summary>

- **Blender가 VDB 파일을 다시 읽지 않는다.** 같은 경로의 파일을 덮어써도 처음 읽은 내용을 계속 쓴다. 그래서 업데이트마다 새 이름(`fog_000001.vdb` …)으로 쓰고 이전 파일은 지운다. 이걸 바꾸면 안개 색이 멈춘다.
- **macOS가 BLE 이름을 캐시한다.** 펌웨어로 이름을 바꿔도 예전 이름이 보일 수 있다. `receive.py`는 광고 패킷의 이름을 쓴다.
- **BLE가 가끔 끊긴다.** 수신기가 자동으로 다시 연결한다. 확인할 때 약 15초 비는 경우가 한 번 있었다.
- **BLE 패킷은 20바이트씩 나눠 보낸다.** 최소 MTU에서도 잘리지 않게 하려고. 수신기가 줄바꿈 기준으로 다시 붙인다.
- **ESP32 플래시를 85% 쓴다.** 큰 라이브러리를 추가해서 넘치면 파티션 설정을 바꿔야 한다.
- **처음 켠 SCD41의 CO₂가 높게 나왔다** (1400~1500 ppm). 데이터시트는 조립 직후 정확도가 일시적으로 떨어질 수 있고 5일 뒤 보정으로 회복된다고 한다.

</details>

## 저장소 밖에서 넘겨받을 것

이 저장소에 없는 것들이다. 넘겨줄 때 같이 챙긴다.

- **보드 4대와 SCD41 센서, 데이터 전송용 USB 케이블.** 보드에 FoV-1~4 번호 스티커.
- **저장소 접근 권한.** 비공개 저장소라 협업자 초대가 필요하다.
- **Mac.** macOS에서만 확인했다. Windows는 Blender 경로, 시리얼 포트 이름(`COM3` 등), Bluetooth 권한 설정이 다르다.
- **수신은 Mac 한 대에서만.** 보드 하나는 BLE 연결을 하나만 받는다. 두 사람이 동시에 `receive.py`를 켜면 먼저 붙은 쪽만 데이터를 받는다.
- **측정 원본(`data/`).** 저장소에 올리지 않았다. 지금까지는 FoV-4 테스트 기록뿐이다.

## 다음 할 일

1. FoV-1~3에 SCD41 펌웨어 올리기, 센서 7개 더 연결 (2.0 m 자리는 GPIO 32/33)
2. 보드 4개 실제 위치를 정해서 `config.json`의 `boards`에 넣기
3. 목표 온습도 정하기 (`target`)
4. 센서 8개를 한곳에 모아 보정 측정 (`--calib`)
5. 측정 계획: 보정 2시간 1회, 평소 상태 2시간 3회, 냉난방기 1시간 2~3회, 환기 1시간 1~2회, 마지막에 보정 재확인 1시간 (총 약 13시간)
