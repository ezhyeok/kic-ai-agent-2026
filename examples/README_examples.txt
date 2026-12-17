# 가상의 선정 논리(시연용). 실제 KIC 또는 어느 기관의 선정 사유가 아님. 데이터는 SEC 공개 공시.
- sample_thesis.txt: 개발용 가상 운용사(Sample Value Partners)용
- akre_thesis_hypothetical.txt: 실제 운용사의 SEC 공시로 시연하기 위한 가상의 선정 논리

dodge_cox_thesis_hypothetical.txt, gardner_russo_thesis_hypothetical.txt, polen_thesis_hypothetical.txt, weitz_thesis_hypothetical.txt, davis_thesis_hypothetical.txt
  - 비교 실험용 가상의 선정 논리. 각 운용사의 공개된 운용 방식을 바탕으로 썼다. 실제 KIC 또는 어느 기관의 선정 사유가 아니며 투자 의견이 아니다.
  - 데이터는 SEC 공개 공시(13F, IAPD, Form ADV).

sample_account_holdings.csv, sample_account_thesis_hypothetical.txt
  - 위탁 계좌 보유내역 파일로 점검하는 기능의 시연용 예시(새 점검 화면의 '위탁 계좌(파일)' → '예시로 채우기'가 이 둘을 채운다).
  - 지어낸 가상 계좌(시연용 가상 계좌 A)의 분기말 보유내역 4개 기준일과 그 계좌의 가상 선정 논리다. 실제 계좌·실제 운용사와 무관하다.
  - 마지막 기준일에 단일 종목 비중이 20%를 넘고 옵션 한 건이 생기도록 만들었다(가이드라인 점검을 보여 주려는 것).
  - 명령줄: python -m diligent.run --holdings-file examples/sample_account_holdings.csv --thesis-file examples/sample_account_thesis_hypothetical.txt
