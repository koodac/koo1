# 새프로젝트 (재시작 2026-05-03)

이전에 루트에 흩어져 있던 앱·DB·스크립트는 **`260503_ver01/`** 으로 옮겨 두었습니다.  
이제 이 폴더 루트는 **`koo_team` 패키지** 기준으로 다시 쌓아 올리면 됩니다.

## 실행 (골격)

```bash
cd "바탕화면/새프로젝트"
python -m koo_team
```

## 설정

- `env.example` 을 복사해 `.env` 로 저장한 뒤 값을 채웁니다.

## 의존성

```bash
pip install -r requirements.txt
```

---

이전 구현을 참고할 때는 `260503_ver01/` 안의 소스·`history.json`·`database.db` 등을 보시면 됩니다.
