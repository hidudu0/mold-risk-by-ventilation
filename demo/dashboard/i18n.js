// 한/영 전환. 한국어가 원문이고, 영어는 아래 사전에 있는 말로 바꾼다.
// 화면 글자(DOM)는 MutationObserver가 바뀔 때마다 번역하고, 캔버스 글자는 app.js에서 tr()로 감싼다.
// ponytail: 문장 통째 → 없으면 사전 구절을 긴 것부터 바꿈. 새 한국어 문구를 넣으면 EN에도 한 줄 추가할 것
const EN = {
  'EC4218 · 기초시각화': 'EC4218 · Fundamentals of Visualization',
  'ROOM AVG RH · 방 평균 상대습도': 'ROOM AVG RH',
  'SENSORS · 센서': 'SENSORS',
  'SENSORS · 화장실': 'SENSORS · BATHROOM',
  'SPOTS · 가장 심한 곳': 'SPOTS · WORST',
  'RH · 샤워 후 30분': 'RH · 30 MIN AFTER SHOWER',
  'LIVE · 지금 이 방': 'LIVE · THIS ROOM NOW',
  'OFFLINE · 서버 꺼짐': 'OFFLINE · SERVER DOWN',
  'SIMULATION · 가짜 데이터': 'SIMULATION · FAKE DATA',
  'STALE · 새 값 없음': 'STALE · NO NEW DATA',
  'WAITING · 수신 대기': 'WAITING · NO DATA YET',
  '곰팡이 가능성': 'Mold risk',
  '나머지 값': 'More',
  '가장 위험한 곳': 'Riskiest spot',
  '이슬점': 'dew point',
  '벽 추정': 'wall (est.)',
  '벽 표면 습도 추정': 'wall surface RH (est.)',
  '벽이 이슬점보다 차가워지면 물이 맺힌다': 'Water forms when the wall is colder than the dew point',
  '이 상태가 계속되면': 'If this continues,',
  'VTT 곰팡이 모델 · 가장 민감한 재질 기준': 'VTT mold model · most sensitive material',
  '결로 · 여유 = 벽 온도 − 이슬점': 'Condensation · margin = wall temp − dew point',
  '없음 · 여유 2 °C 넘음': 'None · margin over 2 °C',
  '직전 · 0–2 °C': 'Close · 0–2 °C',
  '생김 · 0 이하': 'Forming · 0 or below',
  '곰팡이 · 지금 상태가 계속되면 자라기 시작까지': 'Mold · time until growth if this continues',
  '낮음 · 12주 넘게, 안 자람': 'Low · over 12 wk or never',
  '주의 · 4–12주': 'Watch · 4–12 wk',
  '높음 · 4주 안': 'High · within 4 wk',
  '벽 온도는 재지 않고 공기보다 3 °C 낮다고 가정한 추정': 'Estimate: wall assumed 3 °C colder than air (not measured)',
  '계속돼도 곰팡이가 자라지 않음 (표면 습도가 임계값 아래)': "Mold won't grow even if this continues (surface RH below threshold)",
  '곰팡이가 자라기 시작': 'mold starts growing',
  'S 현장 설정 · B 화장실 실험 · F 전체화면 · 드래그 회전': 'S setup · B bathroom test · F fullscreen · drag to rotate',
  'B · 왼쪽 위 창 누르면 실시간으로 돌아감 · 드래그 회전': 'B · tap the top-left window to go back to live · drag to rotate',
  '곰팡이 위험': 'Mold danger',
  '곰팡이 주의': 'Mold watch',
  '건조': 'Dry',
  '적정': 'Good',
  '습함': 'Humid',
  '안 자람': 'never',
  '없음': 'None',
  '직전': 'Close',
  '생김': 'Forming',
  '낮음': 'Low',
  '높음': 'High',
  '여유': 'margin',
  '표면': 'surface',
  '끊김': 'lost',
  '마지막 값': 'last value',
  '위치 없음': 'no position',
  '11.15 화장실 실험': '11.15 bathroom test',
  'GIST 기숙사 화장실': 'GIST dorm bathroom',
  '2026.11.15 실험': '2026.11.15 test',
  '샤워 끝나고': 'after shower:',
  '하루 한 번 샤워': 'one shower a day',
  '눌러서 크게 보기': 'tap to enlarge',
  '눌러서 돌아가기': 'tap to go back',
  '습도 · 공기 상대습도 (센서 4개 측정값을 섞음)': 'Humidity · air RH (blend of 4 sensors)',
  '색 범위 = 지금 네 센서의 가장 낮은~높은 값 · 30분을 17초로 재생': 'Color range = lowest–highest of the 4 sensors now · 30 min played in 17 s',
  '방 평균 상대습도 · 세 번 샤워하고 끝난 뒤 30분씩 잼 (센서 4개, 1분 평균)': 'Room average RH · measured 30 min after each of 3 showers (4 sensors, 1-min mean)',
  '결로 · 샤워 끝나고 벽에 맺힌 물 (표면 모델 추정)': 'Condensation · water on walls after the shower (surface model estimate)',
  '표면 온도가 이슬점보다 낮으면 물이 맺힘 · 샤워 직후부터 젖어 있다가 마른다고 가정 · 벽 뒤 22 °C': 'Water forms when the surface is below the dew point · assumes wet from shower end until dry · 22 °C behind wall',
  '벽·바닥·천장 중 지금 물이 맺힌 넓이': 'Share of walls, floor and ceiling wet now',
  '30분 내내 젖은 곳': 'wet all 30 min',
  '가장 오래 젖은 곳': 'wet longest',
  '물이 많이 맺힘': 'Lots of water',
  '군데군데 젖음': 'Wet in patches',
  '거의 마름': 'Almost dry',
  '물방울 = 아직 젖은 곳': 'Droplet = still wet',
  '진할수록 오래 젖음': 'darker = wet longer',
  '곰팡이 · 하루 한 번 샤워하고 8주 (VTT 곰팡이 지수)': 'Mold · one shower a day for 8 weeks (VTT mold index)',
  '8주 값 = 표면 모델 + VTT 식 · 1–7주는 8주 값에서 역산 추정': 'Week 8 = surface model + VTT · weeks 1–7 back-calculated from week 8',
  '8주 뒤 지수': 'index at 8 wk',
  '주의 0.3 · 자라는 중 1 · 눈에 보임 3': 'watch 0.3 · growing 1 · visible 3',
  '곰팡이 지수': 'Mold index',
  '눈에 보임': 'Visible',
  '자라는 중': 'Growing',
  '괜찮음': 'OK',
  '주의': 'Watch',
  '드문드문': 'Sparse',
  '가득': 'Covered',
  '젖은 곳': 'Wet',
  '습도': 'Humidity',
  '결로': 'Condensation',
  '곰팡이': 'Mold',
  '연속': 'smooth',
  '단계': 'steps',
  '안개': 'fog',
  '색 ': 'color ',
  '문 닫음': 'Door closed',
  '문 닫고 환풍기': 'Door closed + fan',
  '문 열고 환풍기': 'Door open + fan',
  '샤워기 위': 'Above shower',
  '샤워대 중간': 'Shower, mid',
  '세면대 위': 'Above sink',
  '변기 뒤': 'Behind toilet',
  '세면대·샤워기 쪽 벽': 'Sink/shower wall',
  '샤워부스 안쪽 벽': 'Shower back wall',
  '샤워부스 쪽 구석': 'shower-side corner',
  '샤워부스 안': 'inside shower',
  '샤워부스 쪽': 'shower side',
  '세면대 쪽 구석': 'sink-side corner',
  '변기 쪽 구석': 'toilet-side corner',
  '천장 모서리': 'ceiling edge',
  '모서리 (문 쪽)': 'corner (door side)',
  '모서리 (변기 쪽)': 'corner (toilet side)',
  '문 쪽 벽': 'Door wall',
  '바닥 줄눈 근처': 'near floor grout',
  '변기 주변': 'around toilet',
  '바닥': 'Floor',
  '높이': 'height',
  '창문': 'Window',
  '결로 가능성 · 여유 = 벽 표면 온도 − 공기 이슬점': 'Condensation risk · margin = wall surface temp − air dew point',
  '여유 4 °C 넘음': 'margin over 4 °C',
  '직전 · 2 °C': 'close · 2 °C',
  '결로 · 0 이하': 'water forms · 0 or below',
  '0 이하면 벽에 물이 맺힘 · 표면 온도는 벽 재질로 계산한 추정 (벽 뒤 22 °C 가정) · 30분을 17초로 재생': 'At 0 or below water forms on the wall · surface temp estimated from wall materials (22 °C behind wall) · 30 min played in 17 s',
  '결로 생김': 'Condensing',
  '결로 직전': 'Close to condensing',
  '여유 있음': 'Safe margin',
  '벽·바닥·천장 중 지금 결로가 생기는 넓이 (여유 0 이하)': 'Share of walls, floor and ceiling condensing now (margin ≤ 0)',
  '직전(2 °C 이하)까지': 'incl. close (≤ 2 °C):',
  '가장 아슬아슬한 곳 여유': 'closest spot, margin',
  '입구 유리벽': 'Entry',
  '창가 바': 'Window',
  '책장': 'Bookshelf',
  '출입문': 'Door',
  '냉난방기': 'AC unit',
  '중앙': 'Center',
  '현장 설정': 'Site setup',
  '① 스캔 고르기 ② 보드 버튼 → 바닥 클릭 (다음 보드로 넘어감) ③ 끝': '① pick scan ② board button → click floor (moves to next board) ③ done',
  '바뀔 때마다 자동 저장 · 화면 오른쪽 = 방 +x, 위 = 방 +y · 격자 0.5 m': 'Saved on every change · screen right = room +x, up = room +y · grid 0.5 m',
  '스캔에서 읽기': 'Read from scan',
  '센서 높이 (m)': 'Sensor height (m)',
  '닫기 (S)': 'Close (S)',
  '스캔 없음 · 상자로 표시': 'no scan · shown as box',
  '스캔 불러오는 중…': 'loading scan…',
  '스캔을 못 읽음': "can't read scan",
  '상자로 표시': 'shown as box',
  '이 스캔에는 scan_fix.py 판이 없음 · 방 크기를 직접 입력': 'No scan_fix.py planes in this scan · enter room size',
  '위치 이름 (예: 창문)': 'location name (e.g. window)',
  '저장 실패: 서버 꺼짐': 'Save failed: server down',
  '저장 실패: ': 'Save failed: ',
  '저장됨 ': 'Saved ',
  '스캔': 'Scan',
  '방 (m)': 'Room (m)',
  '현장 설정 (S)': 'Site setup (S)',
  '습도 색 바꾸기 a → b → c': 'change humidity colors a → b → c',
};
const KEYS = Object.keys(EN).sort((a, b) => b.length - a.length);
const UNITS = [[/약 (\d+)\s?일 뒤 mold starts growing/g, 'mold starts growing in ~$1 days'], [/약 (\d+)\s?주 뒤 mold starts growing/g, 'mold starts growing in ~$1 wk'],
  [/(\d+)\s?일 뒤/g, 'in $1 days'], [/(\d+)\s?주 뒤/g, 'in $1 wk'], [/(\d+)\s?분씩/g, '$1 min each'], [/(\d+)\s?초/g, '$1 s'], [/(\d+)\s?일째/g, 'day $1'], [/(\d+)\s?분/g, '$1 min'], [/(\d+)\s?주/g, '$1 wk']];
const HANGUL = /[가-힣]/;
export let lang = localStorage.getItem('lang') === 'en' ? 'en' : 'ko';

export function tr(s) {
  if (lang === 'ko' || !s || !HANGUL.test(s)) return s;
  if (EN[s] != null) return EN[s];
  for (const k of KEYS) if (s.includes(k)) s = s.split(k).join(EN[k]);
  for (const [re, to] of UNITS) s = s.replace(re, to);
  return s;
}

const orig = new WeakMap();  // 텍스트 노드 → 한국어 원문 (되돌릴 때)
function fix(n) {
  if (n.nodeType === 3) {
    if (lang === 'en' && HANGUL.test(n.nodeValue)) { const t = tr(n.nodeValue); if (t !== n.nodeValue) { orig.set(n, n.nodeValue); n.nodeValue = t; } }
    else if (lang === 'ko' && orig.has(n)) { n.nodeValue = orig.get(n); orig.delete(n); }
    return;
  }
  if (n.nodeType !== 1 || n.tagName === 'SCRIPT' || n.tagName === 'STYLE') return;
  if (n.title) { n.dataset.koTitle ??= n.title; n.title = lang === 'en' ? tr(n.dataset.koTitle) : n.dataset.koTitle; }
  for (const c of n.childNodes) fix(c);
}
new MutationObserver(list => {
  if (lang === 'ko') return;
  for (const m of list) m.type === 'characterData' ? fix(m.target) : m.addedNodes.forEach(fix);
}).observe(document.body, { childList: true, subtree: true, characterData: true });

export function setLang(l) {
  lang = l;
  localStorage.setItem('lang', l);
  document.documentElement.lang = l;
  document.title = l === 'en' ? 'Study Climate · Live humidity' : 'Study Climate · 실시간 습도';
  fix(document.body);
  dispatchEvent(new Event('langchange'));
}
if (lang === 'en') setLang('en');
