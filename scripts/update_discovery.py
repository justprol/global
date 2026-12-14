#!/usr/bin/env python3
"""discovery.json 생성: '글로벌자산운용실' 시트 Discovery 탭(웹에 게시한 CSV)을 그대로 옮긴다.

시트 구조
- 1행: 수집용 설정(CSS 선택자·기준일). AH1(최근 종가 위)의 날짜만 asOf로 사용
- 2행: 열 그룹(DISCOVERY, BUSINESS MODEL, QUALITY, GROWTH, EPS REVISION, VALUATION, MOMENTUM, OTHERS)
- 3행: 열 이름
- 4행~: A열 번호가 있으면 종목 행, 비어 있고 B열에 이름이 있으면 사업군 행(F열 설명)

값은 시트에 표시된 문자열 그대로 저장한다(계산·보정 없음).
CSV를 받지 못했거나 구조가 다르거나 오류 셀이 많으면 기존 discovery.json을 유지하고 실패로 끝낸다.
"""
import csv, io, json, os, re, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

SHEET_ID = '1__1DYGhgQDT0a2Rawv9o_D9uFLtItNRUos_pKZo8QxU'
GID = '1934835272'  # Discovery 탭
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'discovery.json')
KST = timezone(timedelta(hours=9))
UA = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'}

# 웹 게시 주소. 저장소 변수 DISCOVERY_CSV_URL(설정 > Secrets and variables > Actions > Variables)이 있으면 그것을 먼저 사용
CANDIDATES = [u for u in [
    os.environ.get('DISCOVERY_CSV_URL', '').strip(),
    'https://docs.google.com/spreadsheets/d/e/2PACX-1vT2hzFTKSxI9mqL69Ud7-7bnTJm2sqk0sXJ3bdXiWB6DuykfHoBWeu1Ls3VX4G3tUNPl85nNzDmB7-c/pub?gid=1934835272&single=true&output=csv',
    f'https://docs.google.com/spreadsheets/d/{SHEET_ID}/pub?gid={GID}&single=true&output=csv',
    f'https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={GID}',
] if u]

ERR_RE = re.compile(r'^(#N/A|#REF!|#VALUE!|#ERROR!|#NAME\?|#DIV/0!|#NUM!|Loading\.\.\.)', re.I)
MIN_STOCKS = 50        # 종목 행이 이보다 적으면 구조 이상으로 판단
MAX_ERR_RATIO = 0.03   # 종목 행 셀 중 시트 오류값 비율 상한


def fetch():
    errs = []
    for url in CANDIDATES:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=60) as r:
                    body = r.read().decode('utf-8-sig')
                    ctype = r.headers.get('Content-Type', '')
                if 'text/html' in ctype or body.lstrip().startswith('<'):
                    raise ValueError('CSV 대신 HTML 응답(웹 게시 안 됨 또는 로그인 필요)')
                return url, body
            except Exception as e:  # noqa: BLE001
                errs.append(f'{url.split("?")[0][-40:]}: {e}')
                if '401' in str(e) or '403' in str(e) or 'HTML' in str(e):
                    break
                time.sleep(3)
    raise RuntimeError(' / '.join(errs[-4:]))


def parse(body):
    rows = list(csv.reader(io.StringIO(body)))
    if len(rows) < 4:
        raise ValueError(f'행 수 부족: {len(rows)}')
    width = max(len(r) for r in rows[:3])
    rows = [r + [''] * (width - len(r)) for r in rows]
    head = [c.strip() for c in rows[2]]
    if '종목명' not in head or '티커' not in head:
        raise ValueError('3행에 종목명·티커 열이 없음')
    # 끝쪽 빈 열 제거
    while head and not head[-1] and not rows[1][len(head) - 1].strip():
        head.pop()
    n = len(head)
    # 열 그룹: 2행에서 이름이 나오는 위치부터 다음 이름 전까지
    groups, cur = [], None
    for i in range(n):
        g = rows[1][i].strip()
        if g:
            cur = [g, i, i]
            groups.append(cur)
        elif cur:
            cur[2] = i
    if not groups or groups[0][1] != 0:
        groups.insert(0, ['DISCOVERY', 0, (groups[0][1] - 1) if groups else n - 1])
    i_name, i_tk = head.index('종목명'), head.index('티커')
    as_of = ''
    if '최근 종가' in head:
        v = rows[0][head.index('최근 종가')].strip()
        if re.match(r'^\d{4}-\d{2}-\d{2}$', v):
            as_of = v
    sectors, cur, cells, bad = [], None, 0, 0
    for r in rows[3:]:
        r = [c.strip() for c in r[:n]] + [''] * max(0, n - len(r))
        if not any(r):
            continue
        if r[0] and r[i_tk]:
            if cur is None:
                cur = {'name': '기타', 'desc': '', 'rows': []}
                sectors.append(cur)
            cur['rows'].append(r)
            cells += n
            bad += sum(1 for c in r if ERR_RE.match(c))
        elif not r[0] and r[i_name]:
            di = head.index('사업 내용') if '사업 내용' in head else 5
            cur = {'name': r[i_name], 'desc': r[di], 'rows': []}
            sectors.append(cur)
    sectors = [s for s in sectors if s['rows']]
    stocks = sum(len(s['rows']) for s in sectors)
    if stocks < MIN_STOCKS:
        raise ValueError(f'종목 행 {stocks}개(최소 {MIN_STOCKS})')
    ratio = bad / cells if cells else 1
    if ratio > MAX_ERR_RATIO:
        raise ValueError(f'오류·로딩 셀 비율 {ratio:.1%}(상한 {MAX_ERR_RATIO:.0%}) — 시트 계산 중으로 보고 이번 갱신 건너뜀')
    return {
        'asOf': as_of,
        'cols': [h.replace('\n', ' ') for h in head],
        'colGroups': [[g, a, b] for g, a, b in groups],
        'sectors': sectors,
        'stockCount': stocks,
        'errCells': bad,
    }


def main():
    try:
        url, body = fetch()
    except Exception as e:  # noqa: BLE001
        # 웹 게시 전이거나 일시적 접속 실패: 경고만 남기고 기존 파일 유지(2시간마다 실패 메일이 가지 않도록)
        print(f'::warning::Discovery CSV를 받지 못함(기존 파일 유지): {e}')
        return
    try:
        d = parse(body)
    except Exception as e:  # noqa: BLE001
        print(f'::error::Discovery 시트 구조·값 이상(기존 파일 유지): {e}')
        sys.exit(1)
    old = None
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding='utf-8'))
        except Exception:  # noqa: BLE001
            old = None
    same = old and {k: old.get(k) for k in ('asOf', 'cols', 'colGroups', 'sectors')} == {k: d[k] for k in ('asOf', 'cols', 'colGroups', 'sectors')}
    if same:
        print('변경 없음')
        return
    d['fetchedAt'] = datetime.now(KST).isoformat(timespec='seconds')
    d['source'] = "글로벌자산운용실 시트 'Discovery' 탭(웹 게시 CSV)"
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, separators=(',', ':'))
    print(f"저장: 종목 {d['stockCount']}개, 사업군 {len(d['sectors'])}개, 열 {len(d['cols'])}개, 기준일 {d['asOf'] or '미표기'}, 오류 셀 {d['errCells']}")


if __name__ == '__main__':
    main()
