# 신규 내부 일반 64건 전체 필드 검토 초안

문장·업무 방향 채택 후 작성한 정답 초안. 아직 정답 동결 또는 모델 실행하지 않았다. 모든 값은 이번 발화에 한정하며 기존 수집값은 입력에만 둔다. 문자열은 허용값 1개 초안이며 모든 공란은 null이다. 모든 change_field=null, offered_alternative_times=[]; 같은 후속 상태라도 독립 대화다.

## A/S 접수 (고객센터:a/s 접수)

후속 상태: `collecting_service_request`. greeting 입력: `{"model_name": null, "occurred_at": null, "preferred_schedule": null, "product_type": null, "safety_status": null, "service_channel": null, "symptom": null}`. 후속 입력: `{"model_name": null, "occurred_at": null, "preferred_schedule": null, "product_type": "전기 재봉틀", "safety_status": null, "service_channel": null, "symptom": null}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT01 | 전기 재봉틀을 켜면 바늘은 움직이는데 천을 밀어 주는 부분이 멈춰요. 점검 접수하고 싶습니다. | `service_request` | `provide_details` | `{"model_name": null, "occurred_at": null, "preferred_schedule": null, "product_type": "전기 재봉틀", "safety_status": null, "service_channel": null, "symptom": "바늘은 움직이지만 천을 밀어 주는 부분이 멈춤"}` |
| NT02 | 재봉틀에 실을 끼우는 순서를 안내받을 수 있을까요? | `service_request` | `unknown` | `{"model_name": null, "occurred_at": null, "preferred_schedule": null, "product_type": null, "safety_status": null, "service_channel": null, "symptom": null}` |
| NT03 | 모델명은 SW-417입니다. 페달을 밟아도 속도가 일정하게 유지되지 않아요. | `service_request` | `provide_details` | `{"model_name": "SW-417", "occurred_at": null, "preferred_schedule": null, "product_type": null, "safety_status": null, "service_channel": null, "symptom": "페달을 밟아도 속도가 일정하지 않음"}` |
| NT04 | 재봉틀에 맞는 바늘 종류를 어떻게 선택하나요? | `service_request` | `unknown` | `{"model_name": null, "occurred_at": null, "preferred_schedule": null, "product_type": null, "safety_status": null, "service_channel": null, "symptom": null}` |

## 요금/약정 (고객센터:요금/약정 상담)

후속 상태: `collecting_plan_contract`. greeting 입력: `{"consent_scope": null, "consultation_goal": null, "current_service": null, "inquiry_type": null}`. 후속 입력: `{"consent_scope": null, "consultation_goal": null, "current_service": null, "inquiry_type": "plan_change"}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT05 | 인터넷 약정이 다음 달에 끝나는데 재약정할 때 월 요금이 어떻게 달라지는지 상담받고 싶어요. | `plan_contract_consultation` | `provide_details` | `{"consent_scope": null, "consultation_goal": "재약정 시 월 요금 변화 확인", "current_service": "인터넷 약정이 다음 달에 만료됨", "inquiry_type": "contract_expiry"}` |
| NT06 | 휴대폰을 분실했는데 원격 잠금은 어떻게 하나요? | `plan_contract_consultation` | `unknown` | `{"consent_scope": null, "consultation_goal": null, "current_service": null, "inquiry_type": null}` |
| NT07 | 지금은 기본 인터넷 상품을 사용하고 있고 약정 없이 이용할 수 있는 상품을 살펴보고 싶어요. | `plan_contract_consultation` | `provide_details` | `{"consent_scope": null, "consultation_goal": "약정 없이 이용 가능한 상품 검토", "current_service": "기본 인터넷 상품", "inquiry_type": null}` |
| NT08 | 집에 설치된 모뎀의 전원 표시등이 꺼졌는데 점검할 수 있나요? | `plan_contract_consultation` | `unknown` | `{"consent_scope": null, "consultation_goal": null, "current_service": null, "inquiry_type": null}` |

## 인터넷/통화 문제 (고객센터:인터넷/통화 문제 문의)

후속 상태: `collecting_network_issue`. greeting 입력: `{"next_action": null, "occurred_at": null, "scope": null, "service_type": null, "symptom": null, "troubleshooting_done": null}`. 후속 입력: `{"next_action": null, "occurred_at": null, "scope": null, "service_type": "voice_call", "symptom": "통화 중 연결 끊김", "troubleshooting_done": null}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT09 | 휴대폰으로 전화를 걸면 연결음은 들리는데 받는 순간 통화가 끊깁니다. 점검해주세요. | `network_call_issue` | `provide_details` | `{"next_action": null, "occurred_at": null, "scope": null, "service_type": "voice_call", "symptom": "연결음은 들리지만 상대방이 받는 순간 통화 끊김", "troubleshooting_done": null}` |
| NT10 | 공유기를 새로 사려고 하는데 어떤 규격을 보면 될까요? | `network_call_issue` | `unknown` | `{"next_action": null, "occurred_at": null, "scope": null, "service_type": null, "symptom": null, "troubleshooting_done": null}` |
| NT11 | 2026년 12월 5일부터 지하 주차장에서만 통화가 끊겨요. 다른 장소는 괜찮습니다. | `network_call_issue` | `provide_details` | `{"next_action": null, "occurred_at": "2026년 12월 5일부터", "scope": "specific_location", "service_type": null, "symptom": null, "troubleshooting_done": null}` |
| NT12 | 휴대폰을 새로 바꿀 때 쓰던 번호를 유지할 수 있나요? | `network_call_issue` | `unknown` | `{"next_action": null, "occurred_at": null, "scope": null, "service_type": null, "symptom": null, "troubleshooting_done": null}` |

## 결석 사유 전달 (교수님:결석 사유 전달)

후속 상태: `collecting_absence_info`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT13 | 교수님, 윤서진입니다. 2026년 12월 4일 그래픽스 수업에 가족 병원 동행 때문에 참석하지 못했습니다. | `absence_notice` | `provide_absence_info` | `{"absence_date": "2026년 12월 4일", "absence_reason": "가족 병원 동행", "class_name": "그래픽스 수업", "user_name": "윤서진"}` |
| NT14 | 교수님, 이번 학기 성적 공개 일정이 정해졌는지 여쭤보고 싶습니다. | `absence_notice` | `unknown` | `{"absence_date": null, "absence_reason": null, "class_name": null, "user_name": null}` |
| NT15 | 교수님, 2026년 12월 3일 인공지능 실습을 교통사고 현장 정체로 결석했습니다. 김도윤입니다. | `absence_notice` | `provide_absence_info` | `{"absence_date": "2026년 12월 3일", "absence_reason": "교통사고 현장 정체", "class_name": "인공지능 실습", "user_name": "김도윤"}` |
| NT16 | 교수님, 이번 학기에 실습실을 주말에도 이용할 수 있을까요? | `absence_notice` | `unknown` | `{"absence_date": null, "absence_reason": null, "class_name": null, "user_name": null}` |

## 과제 문의 (교수님:과제 문의)

후속 상태: `collecting_assignment_info`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT17 | 교수님, 소프트웨어공학의 요구사항 문서 과제에 사용자 인터뷰 내용을 부록으로 넣어도 될까요? | `assignment_inquiry` | `provide_assignment_info` | `{"assignment_topic": "요구사항 문서 과제", "course_name": "소프트웨어공학", "question": "사용자 인터뷰 내용을 부록으로 넣어도 되는지", "user_name": null}` |
| NT18 | 교수님, 다음 학기 수강 인원 제한이 어떻게 되는지 궁금합니다. | `assignment_inquiry` | `unknown` | `{"assignment_topic": null, "course_name": null, "question": null, "user_name": null}` |
| NT19 | 교수님, 데이터베이스 수업 인덱스 실험 과제에서 측정 결과를 표로만 제출해도 되나요? | `assignment_inquiry` | `provide_assignment_info` | `{"assignment_topic": "인덱스 실험 과제", "course_name": "데이터베이스 수업", "question": "측정 결과를 표로만 제출해도 되는지", "user_name": null}` |
| NT20 | 교수님, 학과에서 운영하는 멘토링 프로그램은 어디서 신청하나요? | `assignment_inquiry` | `unknown` | `{"assignment_topic": null, "course_name": null, "question": null, "user_name": null}` |

## 면담 예약 (교수님:면담 예약)

후속 상태: `collecting_appointment_info`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT21 | 교수님, 졸업 후 석사 진학 준비를 상의하고 싶습니다. 2027년 1월 27일 오전 11시에 면담 가능하실까요? | `appointment_booking` | `provide_appointment_info` | `{"appointment_purpose": "졸업 후 석사 진학 준비 상담", "date": "2027년 1월 27일", "time": "오전 11시", "user_name": null}` |
| NT22 | 교수님, 연구실에서 사용하시는 공개 데이터셋 이름을 알려주실 수 있나요? | `appointment_booking` | `unknown` | `{"appointment_purpose": null, "date": null, "time": null, "user_name": null}` |
| NT23 | 저는 이수빈입니다. 전공 선택 계획 상담을 위해 2027년 2월 3일 오후 4시에 면담하고 싶어요. | `appointment_booking` | `provide_appointment_info` | `{"appointment_purpose": "전공 선택 계획 상담", "date": "2027년 2월 3일", "time": "오후 4시", "user_name": "이수빈"}` |
| NT24 | 교수님, 학과 공용 프린터 사용 신청은 어디서 하나요? | `appointment_booking` | `unknown` | `{"appointment_purpose": null, "date": null, "time": null, "user_name": null}` |

## 배달 지연 (배달:배달 지연 문의)

후속 상태: `collecting_delay_inquiry`. greeting 입력: `{"delay_detail": null, "delay_resolution": null, "inquiry_goal": null, "order_number": null}`. 후속 입력: `{"delay_detail": "예상 도착 시간 경과", "delay_resolution": null, "inquiry_goal": null, "order_number": "H-382"}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT25 | 주문번호 L-713인데 예상 도착 시간보다 35분 늦어지고 있어요. 언제 받을 수 있을까요? | `delivery_delay_inquiry` | `provide_details` | `{"delay_detail": "예상 도착 시간보다 35분 늦음", "delay_resolution": null, "inquiry_goal": "estimated_arrival", "order_number": "L-713"}` |
| NT26 | 지난달 주문 목록을 엑셀로 받을 수 있을까요? | `delivery_delay_inquiry` | `unknown` | `{"delay_detail": null, "delay_resolution": null, "inquiry_goal": null, "order_number": null}` |
| NT27 | 기다린 지 한 시간이 넘었습니다. 지연되면 상담원에게 연결 요청하고 싶어요. | `delivery_delay_inquiry` | `provide_details` | `{"delay_detail": null, "delay_resolution": "agent_handoff", "inquiry_goal": null, "order_number": null}` |
| NT28 | 가게 즐겨찾기를 다른 계정으로 옮기는 방법을 알려주세요. | `delivery_delay_inquiry` | `unknown` | `{"delay_detail": null, "delay_resolution": null, "inquiry_goal": null, "order_number": null}` |

## 주문 변경 (배달:주문 변경)

후속 상태: `collecting_order_change`. greeting 입력: `{"change_type": null, "order_number": null, "requested_change": null, "unavailable_preference": null}`. 후속 입력: `{"change_type": "delivery_address", "order_number": "K-276", "requested_change": null, "unavailable_preference": null}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT29 | 주문번호 R-584에서 샌드위치에 토마토를 빼 달라고 요청하고 싶어요. | `delivery_order_change` | `provide_details` | `{"change_type": "menu_option", "order_number": "R-584", "requested_change": "샌드위치에서 토마토 제외", "unavailable_preference": null}` |
| NT30 | 배달 앱에서 음식 사진만 모아서 볼 수 있나요? | `delivery_order_change` | `unknown` | `{"change_type": null, "order_number": null, "requested_change": null, "unavailable_preference": null}` |
| NT31 | 현재 주문 수령 장소를 지하 1층 안내데스크로 바꿔주세요. | `delivery_order_change` | `provide_details` | `{"change_type": null, "order_number": null, "requested_change": "수령 장소를 지하 1층 안내데스크로 변경", "unavailable_preference": null}` |
| NT32 | 앞으로 결제할 때 사용할 기본 카드를 등록하고 싶어요. | `delivery_order_change` | `unknown` | `{"change_type": null, "order_number": null, "requested_change": null, "unavailable_preference": null}` |

## 환불/재배달 (배달:환불/재배달 문의)

후속 상태: `collecting_refund_redelivery`. greeting 입력: `{"evidence_status": null, "issue_detail": null, "issue_type": null, "order_number": null, "resolution_preference": null}`. 후속 입력: `{"evidence_status": null, "issue_detail": "용기 찌그러짐", "issue_type": "damaged_or_quality", "order_number": "J-683", "resolution_preference": "refund"}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT33 | 주문번호 P-269인데 주스 두 병 중 한 병의 뚜껑이 열린 상태로 도착했어요. 새 상품을 보내주세요. | `delivery_refund_redelivery` | `provide_details` | `{"evidence_status": null, "issue_detail": "주스 두 병 중 한 병의 뚜껑이 열린 상태로 도착", "issue_type": "damaged_or_quality", "order_number": "P-269", "resolution_preference": "redelivery"}` |
| NT34 | 배달 용기에 붙은 스티커는 어떻게 떼면 깨끗하게 떨어질까요? | `delivery_refund_redelivery` | `unknown` | `{"evidence_status": null, "issue_detail": null, "issue_type": null, "order_number": null, "resolution_preference": null}` |
| NT35 | 찌그러진 용기와 내용물 상태를 찍은 사진이 있습니다. | `delivery_refund_redelivery` | `provide_details` | `{"evidence_status": "available", "issue_detail": null, "issue_type": null, "order_number": null, "resolution_preference": null}` |
| NT36 | 식당의 영업시간을 앱에 제안하려면 어떻게 하나요? | `delivery_refund_redelivery` | `unknown` | `{"evidence_status": null, "issue_detail": null, "issue_type": null, "order_number": null, "resolution_preference": null}` |

## 대형폐기물 배출 (시청:대형폐기물 배출)

후속 상태: `collecting_bulky_waste`. greeting 입력: `{"item_name": null, "quantity": null, "region": null, "request_topic": null}`. 후속 입력: `{"item_name": "접이식 의자", "quantity": null, "region": "울산 중구", "request_topic": "place_and_schedule"}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT37 | 대전 서구에 사는데 원목 책상 하나를 버리려고 합니다. 배출 가능한 날짜를 문의드려요. | `bulky_waste_guidance` | `provide_details` | `{"item_name": "원목 책상", "quantity": "하나", "region": "대전 서구", "request_topic": "place_and_schedule"}` |
| NT38 | 공원에 떨어진 낙엽을 치워 달라는 요청은 어디에 하나요? | `bulky_waste_guidance` | `unknown` | `{"item_name": null, "quantity": null, "region": null, "request_topic": null}` |
| NT39 | 배출할 접이식 의자는 모두 세 개입니다. | `bulky_waste_guidance` | `provide_details` | `{"item_name": null, "quantity": "세 개", "region": null, "request_topic": null}` |
| NT40 | 공동주택 복도 조명 고장은 어디에 신고하나요? | `bulky_waste_guidance` | `unknown` | `{"item_name": null, "quantity": null, "region": null, "request_topic": null}` |

## 여권 발급 (시청:여권 발급 문의)

후속 상태: `collecting_passport_inquiry`. greeting 입력: `{"applicant_type": null, "application_channel": null, "application_type": null, "inquiry_topic": null}`. 후속 입력: `{"applicant_type": "adult_self", "application_channel": null, "application_type": "reissue", "inquiry_topic": null}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT41 | 여권을 처음 신청하고 싶습니다. 성인 본인이 직접 방문할 때 준비해야 하는 서류가 무엇인가요? | `passport_guidance` | `provide_details` | `{"applicant_type": "adult_self", "application_channel": "in_person", "application_type": "first_issue", "inquiry_topic": "documents"}` |
| NT42 | 출국 전 공항 주차장 예약은 어떻게 하나요? | `passport_guidance` | `unknown` | `{"applicant_type": null, "application_channel": null, "application_type": null, "inquiry_topic": null}` |
| NT43 | 여권 재발급을 신청했을 때 처리기간을 확인하고 싶습니다. | `passport_guidance` | `provide_details` | `{"applicant_type": null, "application_channel": null, "application_type": null, "inquiry_topic": "processing_time"}` |
| NT44 | 해외에서 결제할 때 원화와 현지 통화 중 어느 쪽을 고르면 되나요? | `passport_guidance` | `unknown` | `{"applicant_type": null, "application_channel": null, "application_type": null, "inquiry_topic": null}` |

## 주민등록 등본 (시청:주민등록 등본 문의)

후속 상태: `collecting_certificate_inquiry`. greeting 입력: `{"applicant_relation": null, "document_type": null, "inquiry_topic": null, "issuance_channel": null}`. 후속 입력: `{"applicant_relation": "self", "document_type": "individual_extract", "inquiry_topic": "fee", "issuance_channel": null}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT45 | 제 주민등록등본을 무인민원발급기에서 발급받고 싶습니다. 수수료가 얼마인가요? | `resident_certificate_guidance` | `provide_details` | `{"applicant_relation": "self", "document_type": "register_copy", "inquiry_topic": "fee", "issuance_channel": "kiosk"}` |
| NT46 | 시립 체육센터 회원 등록은 어떤 절차로 하나요? | `resident_certificate_guidance` | `unknown` | `{"applicant_relation": null, "document_type": null, "inquiry_topic": null, "issuance_channel": null}` |
| NT47 | 주민등록초본은 직접 주민센터에 방문해서 발급받겠습니다. | `resident_certificate_guidance` | `provide_details` | `{"applicant_relation": null, "document_type": null, "inquiry_topic": null, "issuance_channel": "in_person"}` |
| NT48 | 전입신고 후 쓰레기봉투는 새로 어디에서 사나요? | `resident_certificate_guidance` | `unknown` | `{"applicant_relation": null, "document_type": null, "inquiry_topic": null, "issuance_channel": null}` |

## 미용실 예약 (예약:미용실 예약)

후속 상태: `collecting_reservation_info`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT49 | 단발 커트 예약하고 싶습니다. 2027년 2월 6일 오전 11시 김나연입니다. | `reservation` | `continue_collecting` | `{"date": "2027년 2월 6일", "designer": null, "selected_time": null, "service_type": "단발 커트", "time": "오전 11시", "user_name": "김나연"}` |
| NT50 | 두피가 건조할 때 어떤 종류의 샴푸를 쓰면 좋을까요? | `reservation` | `unknown` | `{"date": null, "designer": null, "selected_time": null, "service_type": null, "time": null, "user_name": null}` |
| NT51 | 예약할 때 정소라 디자이너님으로 지정해주세요. | `reservation` | `continue_collecting` | `{"date": null, "designer": "정소라 디자이너님", "selected_time": null, "service_type": null, "time": null, "user_name": null}` |
| NT52 | 매장에서 사용하는 헤어드라이어 브랜드를 알고 싶어요. | `reservation` | `unknown` | `{"date": null, "designer": null, "selected_time": null, "service_type": null, "time": null, "user_name": null}` |

## 병원 예약 (예약:병원 예약)

후속 상태: `asking_time`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT53 | 이비인후과 외래 진료를 2027년 2월 8일로 예약하고 싶습니다. | `reservation` | `continue_collecting` | `{"date": "2027년 2월 8일", "department": "이비인후과", "selected_time": null, "time": null, "user_name": null}` |
| NT54 | 병원에 설치된 무인 수납기의 이용 방법을 알려주세요. | `null` | `unknown` | `{"date": null, "department": null, "selected_time": null, "time": null, "user_name": null}` |
| NT55 | 내과 외래 예약 시간은 오후 1시 반으로 부탁드립니다. | `reservation` | `continue_collecting` | `{"date": null, "department": "내과", "selected_time": null, "time": "오후 1시 반", "user_name": null}` |
| NT56 | 건강검진 결과지를 가족이 대신 받을 수 있는지 궁금합니다. | `null` | `unknown` | `{"date": null, "department": null, "selected_time": null, "time": null, "user_name": null}` |

## 스터디룸 예약 (예약:스터디룸 예약)

후속 상태: `collecting_reservation_info`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT57 | 2027년 2월 10일 오전 9시부터 세 시간, 네 명이 이용할 스터디룸을 예약하고 싶어요. | `reservation` | `continue_collecting` | `{"date": "2027년 2월 10일", "duration": "세 시간", "party_size": "네 명", "selected_time": null, "start_time": "오전 9시", "user_name": null}` |
| NT58 | 프린터에서 한 장 출력하려면 비용이 얼마나 드나요? | `reservation` | `unknown` | `{"date": null, "duration": null, "party_size": null, "selected_time": null, "start_time": null, "user_name": null}` |
| NT59 | 스터디룸 예약자 이름은 강민준이고 총 다섯 명이 이용합니다. | `reservation` | `continue_collecting` | `{"date": null, "duration": null, "party_size": "다섯 명", "selected_time": null, "start_time": null, "user_name": "강민준"}` |
| NT60 | 스터디룸에 있는 의자가 어떤 브랜드인지 알고 싶습니다. | `reservation` | `unknown` | `{"date": null, "duration": null, "party_size": null, "selected_time": null, "start_time": null, "user_name": null}` |

## 식당 예약 (예약:식당 예약)

후속 상태: `collecting_reservation_info`. greeting 입력: `{}`. 후속 입력: `{}`.

| ID | 발화 | intent | user_action | 전체 fields |
| --- | --- | --- | --- | --- |
| NT61 | 2027년 2월 14일 오후 7시에 두 명 예약하고 싶습니다. 예약자는 최은서입니다. | `reservation` | `continue_collecting` | `{"date": "2027년 2월 14일", "party_size": "두 명", "selected_time": null, "time": "오후 7시", "user_name": "최은서"}` |
| NT62 | 가게에서 판매하는 소스만 별도로 살 수 있을까요? | `reservation` | `unknown` | `{"date": null, "party_size": null, "selected_time": null, "time": null, "user_name": null}` |
| NT63 | 식당 예약 인원은 어린이 한 명을 포함해서 총 다섯 명입니다. | `reservation` | `continue_collecting` | `{"date": null, "party_size": "다섯 명", "selected_time": null, "time": null, "user_name": null}` |
| NT64 | 식당에서 사용하는 식기가 어떤 재질인가요? | `reservation` | `unknown` | `{"date": null, "party_size": null, "selected_time": null, "time": null, "user_name": null}` |

## 검토할 경계
- NT05: 약정 만료에 따른 재약정 상담으로 해석. NT07은 이전 상담 목적을 재추출하지 않음.
- NT09: 점검 요청만으로 원격 점검 방식을 확정하지 않음. NT11은 이전 서비스·증상 대신 새 발생 시점·장소 제한을 추출.
- NT27: 기존 지연 상세를 재추출하지 않고 상담원 연결 희망만 기록. NT39·43·47도 기존 필드는 입력에만 보존.
- NT55: 현재 발화에서 내과와 시간 모두 명시하므로 두 값 추출. 예약 직접 분석기 입력은 빈 객체.
- 범위 밖 32건은 현행 계약의 unknown과 전체 공란으로 채점. 실제 사용자 의도가 없다는 뜻은 아님.
- 상태 전이와 독립성 검증은 정답 채택 후 별도로 수행.
