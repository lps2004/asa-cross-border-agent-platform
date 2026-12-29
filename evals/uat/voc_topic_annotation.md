# VOC 主题分类标注手册与逐条依据（UAT-26 独立标注集）

- 标注版本：`voc-topic-m9-v1`；冻结日期：`2026-12-29`
- 数据集：`evals/uat/voc_topic_labeled.jsonl`（60 条 = 5 类 × 12 条；30 dev / 30 test，每类 dev 6 + test 6）
- 数据集冻结 SHA-256：`5f9c014e09f30a5c6395314b1398ee3262abb992a44abc394a788b031fd88497`（同 `evals/uat/voc_topic_labeled.sha256`）
- 独立性：本标注集独立于冻结 v2.1 400 条评测集，不修改冻结集；仅用于 UAT-26 主题分类 macro-F1 验收。

## 1. 标注口径（五类互斥）

| 标签 | 中文 | 判定边界 |
| --- | --- | --- |
| `quality` | 质量问题 | 商品本身功能/材质/工艺/食品质量缺陷（无法开机、失灵、发霉、变质、过敏、掉色等）；不含运输外力导致的包装破损。 |
| `damaged` | 破损/包装 | 运输或包装导致的破损、压扁、变形、开裂、漏液、碎裂、受潮、缓冲不足等；强调运输/包装/内容物被外力损坏。 |
| `wrong_item` | 错发/少发/漏发 | 收到的型号/颜色/尺码/款与下单不符（错发），或数量少于订单、配件/赠品漏寄（少发/漏发）。 |
| `logistics` | 物流延误/清关/配送 | 物流轨迹停滞/不更新、派送慢/晚于承诺、转运或揽收滞留、海关清关扣留等；不包含商品质量或包装破损本身。 |
| `other` | 无理由/其他/中性 | 无理由退货、改变主意、拍错取消、发票/优惠券/流程咨询、正面中性反馈等；未陈述四类投诉主题。 |

### 边界规则

1. 否定优先：明确“没有质量问题/包装完好/不是发错/物流很快/no issues/no damage”等否定或中性表述不按对应投诉类计（例如“商品没有质量问题，只是不想要了”标 `other`）。
2. 多主题并存时按最具体、可执行的首要诉求与规则优先级标注；分类器并列时固定优先级 `wrong_item > damaged > quality > logistics > other`。
3. 语种：中英双语混合，中文 34 条、英文 26 条；每条含原文中逐字出现的 `evidence_span` 与 `rationale`。
4. 标注来源披露：**单标注者项目内标注**（项目作者/维护者），逐条给出可复核的证据片段与理由；**不是第三方独立双盲标注**，报告中不冒称第三方标注。
5. 评估冻结：标注集哈希先于分类器评估冻结；分类器词表仅依据领域先验与 dev 错误分析迭代，test 集标签只在评估时使用，不按结果改标签。

## 2. 样本数量与分层

| 标签 | 中文 | dev | test | 合计 |
| --- | --- | --- | --- | --- |
| `quality` | 质量问题 | 6 | 6 | 12 |
| `damaged` | 破损/包装 | 6 | 6 | 12 |
| `wrong_item` | 错发/少发/漏发 | 6 | 6 | 12 |
| `logistics` | 物流延误/清关/配送 | 6 | 6 | 12 |
| `other` | 无理由/其他/中性 | 6 | 6 | 12 |

## 3. 逐条标注依据（60 条）

| ID | split | label | evidence_span | rationale | text |
| --- | --- | --- | --- | --- | --- |
| VOC-TOPIC-001 | dev | `quality` | 发霉 | 发霉和异味属于商品本身的质量缺陷，不是运输包装破损。 | 收到的净水器滤芯已经发霉，还有异味，根本不能用。 |
| VOC-TOPIC-002 | dev | `quality` | 无法开机 | 功能无法开机且按钮失灵，属于商品质量问题。 | 这台咖啡机用了两天就无法开机，按钮完全失灵。 |
| VOC-TOPIC-003 | dev | `quality` | 做工很差 | 做工差、掉色是商品材质与工艺质量问题。 | 衣服面料做工很差，线头很多，洗一次就严重掉色。 |
| VOC-TOPIC-004 | dev | `quality` | stopped working | Motor failure after one use is a product quality/functional defect. | The blender stopped working after one use, motor is dead. |
| VOC-TOPIC-005 | dev | `quality` | material feels cheap | Poor material and stitching are manufacturing quality issues, not transit damage. | The jacket material feels cheap and the stitching is already fraying. |
| VOC-TOPIC-006 | dev | `quality` | 质量有问题 | 刺鼻气味、过敏并明确质量有问题，归为商品质量主题。 | 口红膏体有刺鼻气味，涂上后过敏，质量有问题。 |
| VOC-TOPIC-007 | test | `quality` | 没有声音 | 充电后无声并明确功能故障，属于质量问题。 | 耳机充电后仍然没有声音，功能故障。 |
| VOC-TOPIC-008 | test | `quality` | 有虫 | 食品有虫、变质属于商品质量缺陷。 | 买的面粉打开就有虫，已经变质了。 |
| VOC-TOPIC-009 | test | `quality` | 开胶 | 鞋底开胶与做工粗糙属于商品工艺质量问题。 | 这双鞋鞋底开胶，做工粗糙。 |
| VOC-TOPIC-010 | test | `quality` | overheats | Overheating and charging failure are functional quality defects. | The charger overheats and no longer charges my phone. |
| VOC-TOPIC-011 | test | `quality` | rancid | Rancid smell and skin rash indicate a product quality/safety defect. | The shampoo smells rancid and caused a rash on my skin. |
| VOC-TOPIC-012 | test | `quality` | 质量问题 | 屏幕闪烁、按键不灵敏且明示质量问题，归为 quality。 | 手表屏幕自己闪烁，按键也不灵敏，明显是质量问题。 |
| VOC-TOPIC-013 | dev | `damaged` | 快递箱被压扁 | 外箱压扁并导致内容物碎裂，属于运输包装破损。 | 快递箱被压扁了，里面的杯子碎成了两半。 |
| VOC-TOPIC-014 | dev | `damaged` | 外包装破损 | 外包装破损、缓冲不足导致边角凹陷，归为破损/包装。 | 外包装破损，缓冲材料太少，商品边角撞凹了。 |
| VOC-TOPIC-015 | dev | `damaged` | 漏液 | 运输包装简陋导致玻璃瓶漏液，归为破损/包装主题。 | 收到的玻璃瓶漏液，纸箱里全是液体，包装太简陋。 |
| VOC-TOPIC-016 | dev | `damaged` | box arrived crushed | Crushed shipping box and cracked contents are transit/packaging damage. | The box arrived crushed and the ceramic plate inside is cracked. |
| VOC-TOPIC-017 | dev | `damaged` | package was torn open | Torn package and leakage are packaging damage. | The package was torn open and the bottle leaked all over the box. |
| VOC-TOPIC-018 | dev | `damaged` | 外箱受潮变形 | 运输中外箱受潮变形并挤压礼盒，归为破损/包装。 | 运输过程中外箱受潮变形，里面的礼盒也挤压坏了。 |
| VOC-TOPIC-019 | test | `damaged` | 纸箱被压坏 | 纸箱压坏并造成收纳盒开裂，属于包装破损。 | 纸箱被压坏，里面的收纳盒裂了一道口子。 |
| VOC-TOPIC-020 | test | `damaged` | 包装袋破了个洞 | 包装袋破洞导致内容物撒漏，归为破损/包装。 | 包装袋破了个洞，粉末撒了一地。 |
| VOC-TOPIC-021 | test | `damaged` | 运输损坏 | 外盒变形、磕碰划痕且明确运输损坏，归为 damaged。 | 外盒严重变形，商品表面有磕碰和划痕，明显是运输损坏。 |
| VOC-TOPIC-022 | test | `damaged` | shipping box was dented | Dented shipping box and shattered lamp shade are transit damage. | The shipping box was dented and the lamp shade arrived shattered. |
| VOC-TOPIC-023 | test | `damaged` | broken during shipping | Cap broken during shipping with spillage is packaging/transit damage. | The bottle cap was broken during shipping and liquid spilled everywhere. |
| VOC-TOPIC-024 | test | `damaged` | 包装简陋 | 包装简陋缺乏缓冲导致外壳碎裂，归为破损/包装。 | 包装简陋没有泡沫，收到时外壳已经碎裂。 |
| VOC-TOPIC-025 | dev | `wrong_item` | 发错货了 | 下单尺码颜色与实际收到不符，属于错发。 | 我下单的是蓝色 M 码，收到的却是黑色 L 码，发错货了。 |
| VOC-TOPIC-026 | dev | `wrong_item` | 少发了一件 | 订单两件只收到一件，属于少发。 | 订单里有两件商品，包裹里只收到一件，少发了一件。 |
| VOC-TOPIC-027 | dev | `wrong_item` | 漏发配件 | 配件包为空、充电线未寄来，属于漏发配件。 | 配件包是空的，说明书提到的充电线没有寄来，漏发配件。 |
| VOC-TOPIC-028 | dev | `wrong_item` | received a white large one | Ordered black medium but received white large, a wrong-item fulfillment error. | I ordered a black medium shirt but received a white large one. |
| VOC-TOPIC-029 | dev | `wrong_item` | missing one of the two items | One of two ordered items is missing from the package (short shipment). | The package is missing one of the two items I ordered. |
| VOC-TOPIC-030 | dev | `wrong_item` | cable is missing | Main product correct but included accessory is missing, classified as missing item. | The box has the right product but the USB cable is missing from the box. |
| VOC-TOPIC-031 | test | `wrong_item` | 型号完全不对 | 购买无线款却收到有线款，属于错发/型号不符。 | 我买的是无线款，收到的却是有线款，型号完全不对。 |
| VOC-TOPIC-032 | test | `wrong_item` | 数量少了 2 瓶 | 应收 12 瓶实收 10 瓶，属于少发/数量短缺。 | 一箱应该有 12 瓶，实际只有 10 瓶，数量少了 2 瓶。 |
| VOC-TOPIC-033 | test | `wrong_item` | 发成了粉色 | 收到颜色与下单颜色不一致，属于错发。 | 收到的颜色和下单的颜色不一样，发成了粉色。 |
| VOC-TOPIC-034 | test | `wrong_item` | different model | Received model differs from ordered model, a wrong-item error. | I received a different model than the one shown on the order. |
| VOC-TOPIC-035 | test | `wrong_item` | one item is missing | Charger included in order was absent from parcel, a missing item. | The order included a charger but it was not in the parcel, so one item is missing. |
| VOC-TOPIC-036 | test | `wrong_item` | only one arrived | Two items ordered but only one arrived, a short shipment. | Two items were ordered, but only one arrived in the package. |
| VOC-TOPIC-037 | dev | `logistics` | 物流五天没有更新 | 物流停滞、更新中断和派送延误，属于物流主题。 | 订单发货后一直停在转运中心，物流五天没有更新，派送严重延误。 |
| VOC-TOPIC-038 | dev | `logistics` | 卡在海关清关 | 海关清关滞留两周未放行，属于物流/清关主题。 | 包裹卡在海关清关已经两周了，一直没有放行。 |
| VOC-TOPIC-039 | dev | `logistics` | 晚了三天 | 派送晚于承诺时间三天，属于配送延误。 | 快递员没有按预约时间派送，比承诺时间晚了三天才送到。 |
| VOC-TOPIC-040 | dev | `logistics` | delivery is delayed | Tracking stale six days and delivery delayed, a logistics issue. | The tracking has not updated for six days and delivery is delayed. |
| VOC-TOPIC-041 | dev | `logistics` | stuck in customs clearance | Parcel stuck in customs clearance for two weeks, a logistics issue. | My parcel has been stuck in customs clearance for two weeks. |
| VOC-TOPIC-042 | dev | `logistics` | arrived a week late | Courier delayed delivery twice and arrived a week late, logistics delay. | The courier delayed delivery twice and the package arrived a week late. |
| VOC-TOPIC-043 | test | `logistics` | 物流信息一直不更新 | 物流轨迹不更新且途中延误，归为物流主题。 | 物流信息一直不更新，客服说包裹在途中延误了。 |
| VOC-TOPIC-044 | test | `logistics` | 被海关扣着 | 清关后仍被海关扣留、配送无期，属于清关/物流问题。 | 清关资料早就提交了，但包裹还是被海关扣着，配送遥遥无期。 |
| VOC-TOPIC-045 | test | `logistics` | 一直没有发出 | 揽收后三天未发出且配送慢，属于物流延误。 | 快递显示已揽收三天了，却一直没有发出，配送太慢。 |
| VOC-TOPIC-046 | test | `logistics` | shipment is delayed | Carrier pickup delay causes shipment delay, a logistics issue. | The shipment is delayed because the carrier has not picked it up yet. |
| VOC-TOPIC-047 | test | `logistics` | Customs held my order | Customs hold for ten days with delivery pending, a logistics/customs issue. | Customs held my order for ten days and delivery is still pending. |
| VOC-TOPIC-048 | test | `logistics` | much longer than promised | Delivery exceeds promised time and tracking shows no movement, logistics delay. | The parcel is taking much longer than promised and the tracking shows no movement. |
| VOC-TOPIC-049 | dev | `other` | 改变主意不想要了 | 明确无质量问题，仅改变主意无理由退货，归为 other。 | 商品没有质量问题，只是我改变主意不想要了，想无理由退货。 |
| VOC-TOPIC-050 | dev | `other` | 拍错了尺码 | 买家自己拍错尺码并要求取消重下，非商品/履约问题，归为 other。 | 我不小心拍错了尺码，想取消订单重新下单。 |
| VOC-TOPIC-051 | dev | `other` | 开增值税发票 | 发票与退货流程咨询，未陈述质量/破损/错发/物流问题，归为 other。 | 请问可以开增值税发票吗？另外怎么申请退货流程？ |
| VOC-TOPIC-052 | dev | `other` | changed my mind | Buyer changed mind with no product or logistics complaint, other. | I changed my mind and would like to return it, no reason. |
| VOC-TOPIC-053 | dev | `other` | invoice | Invoice timing inquiry and thanks, neutral service request, other. | Just asking when the invoice will be issued, thank you. |
| VOC-TOPIC-054 | dev | `other` | works well | Positive neutral feedback with no complaint, other. | The product works well and I am satisfied; no issues at all. |
| VOC-TOPIC-055 | test | `other` | 单纯不想要了 | 商品正常但买家单纯不想要，无理由退货，归为 other。 | 收到货了，挺好的，就是单纯不想要了，申请无理由退货。 |
| VOC-TOPIC-056 | test | `other` | 重复下单了 | 买家重复下单要求取消，无商品或物流投诉，归为 other。 | 不小心重复下单了，想取消多出来的订单。 |
| VOC-TOPIC-057 | test | `other` | 优惠券 | 优惠券咨询，无任何质量/履约投诉，归为 other。 | 请问这款有没有优惠券？怎么领券？ |
| VOC-TOPIC-058 | test | `other` | by mistake | Buyer ordered wrong size by mistake and wants cancellation before shipment, other. | I ordered the wrong size by mistake and want to cancel before shipping. |
| VOC-TOPIC-059 | test | `other` | receipt and invoice | Receipt/invoice request, neutral administrative inquiry, other. | Can you send me the receipt and invoice for my order? |
| VOC-TOPIC-060 | test | `other` | item is fine | Explicitly no complaint and plans to keep item, neutral feedback, other. | No complaints, the item is fine and I will keep it. |

## 4. 复核方式

- 逐条核对 `evidence_span` 是否出现在 `text` 中、`label` 是否符合第 1 节边界、`rationale` 是否说明关键判断依据。
- 运行 `python scripts/eval_voc_topics.py` 重新计算混淆矩阵、各类 P/R/F1、macro-F1 与数据集 sha256。
