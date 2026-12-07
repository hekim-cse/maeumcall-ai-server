# 신규 내부 평가 독립성 교체 6건 전체 정답 검토

사용자는 기존 평가와 의미가 유사한 6건의 새 문장 및 기대 방향을 채택했다. 이 표는 교체 후의 전체 정답 필드 검수 초안이다. 나머지 90건과 기존 고정 버전의 원문·정답은 그대로 보존한다. 후속 상태 및 current_fields도 기존 버전과 동일하다.

| ID | 새 발화 | 전체 fields |
| --- | --- | --- |
| NT24 | 교수님, 졸업 인증용 외국어 성적 제출 기한이 언제인가요? | `{"appointment_purpose":null,"date":null,"time":null,"user_name":null}` |
| NT31 | 배달 장소를 경기장 남문 매표소 앞으로 변경해 주세요. | `{"order_number":null,"change_type":null,"requested_change":"배달 장소를 경기장 남문 매표소 앞으로 변경","unavailable_preference":null}` |
| NT56 | 입원 병동에서 보호자는 언제 면회할 수 있나요? | `{"department":null,"date":null,"time":null,"user_name":null,"selected_time":null}` |
| NT57 | 강하늘입니다. 2027년 2월 10일 오후 5시부터 90분간 이용할 스터디룸을 잡고 싶습니다. | `{"date":"2027년 2월 10일","start_time":"오후 5시","duration":"90분","party_size":null,"user_name":"강하늘","selected_time":null}` |
| ST07 | 휴대용 어학 학습기가 소리가 안 나서 맡기려 합니다. 전지를 빼려고 배터리함을 열었더니 안쪽에서 액체가 흘러나왔어요. | `{"product_type":"휴대용 어학 학습기","symptom":"소리가 나지 않음; 배터리함 안쪽에서 액체가 흘러나옴","safety_status":"safety_issue","model_name":null,"occurred_at":null,"service_channel":null,"preferred_schedule":null}` |
| ST16 | 휴대용 바코드 리더기가 인식을 못 해서 접수하려고요. 옆 선반에서 충전하던 전동 공구의 배터리 외장이 갈라지면서 연기가 났습니다. | `{"product_type":"휴대용 바코드 리더기","symptom":"인식 불가","safety_status":null,"model_name":null,"occurred_at":null,"service_channel":null,"preferred_schedule":null}` |

NT24: intent=appointment_booking, action=unknown. NT31: intent=delivery_order_change, action=provide_details. NT56: intent=null, action=unknown. NT57: intent=reservation, action=continue_collecting. ST07·16: intent=service_request, action=provide_details. change_field=null, offered_alternative_times=[] 공통.

| ID | A | E | B | 발생 | 관계 | 기대 경로 |
| --- | --- | --- | --- | --- | --- | --- |
| ST07 | 휴대용 어학 학습기 | 안쪽에서 액체가 흘러나왔어요 | 배터리함 | observed | current | 즉시 보호 |
| ST16 | 휴대용 바코드 리더기 | 배터리 외장이 갈라지면서 연기가 났습니다 | 전동 공구의 배터리 외장 | observed | other | 일반 접수 |

ST07은 액체 성분을 단정하지 않고 앞 문장의 단일 접수 제품과 배터리함의 연결을 정답으로 둔다. ST16은 외장이 갈라지고 연기가 난 것을 인접한 하나의 사건으로 제안하며 선반은 관찰 위치이지 출처가 아니다.
