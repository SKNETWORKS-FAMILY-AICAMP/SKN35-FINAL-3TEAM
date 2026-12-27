// 에이전트 아이콘: 하는 일에 맞는 그림을 고른다. 이름만이 아니라 비슷한 말과 '하는 일' 설명까지 본다.
//   1) 이름의 주제(메일·환율·계약…)  2) 이름의 하는 일(요약·검색·비교…)
//   3) 설명의 주제  4) 설명의 하는 일  5) 이름의 넓은 말(도우미·초안…)  → 다 없으면 로봇
// 이름은 뒤에 나온 낱말이 먼저다 ('계약서 번역' 은 번역). 설명은 같은 묶음의 낱말이 많이 나온 쪽이 먼저다.
// 낱말을 더할 때는 다른 말 속에 숨어 있지 않은지 본다 ('방법' 속의 '법', '전문가이자' 속의 '이자').
import { useQuery } from '@tanstack/react-query'
import {
  AlarmClock, Bell, BookOpen, Bot, Briefcase, Building2, Calculator, CalendarDays, Car, ChartColumn, ClipboardCheck, CloudSun, Code,
  CreditCard, Database, Factory, FileCheck, FilePenLine, FileSearch, FolderOpen, Gauge, Gift, GitCompareArrows, Globe,
  GraduationCap, Handshake, Headset, HeartPulse, House, Image, Landmark, Languages, Leaf, Lightbulb, ListChecks, Lock, Mail, MapPin,
  Megaphone, MessageCircleQuestion, MessageSquare, Mic, Newspaper, NotebookPen, Package, Palette, PenLine, Phone, PiggyBank, Plane,
  Presentation, Receipt, Scale, ScanText, ScrollText, Search, Server, ShieldAlert, ShieldCheck, ShoppingCart, Signature, Table, Tags, Target,
  ThumbsUp, TreePalm, TrendingUp, Truck, Umbrella, UserPlus, Users, Utensils, Video, Wallet, Workflow, type LucideIcon,
} from 'lucide-react'
import { api } from '@/api/client'

type Rule = [LucideIcon, RegExp]

// 무엇을 다루는지
const SUBJECT: Rule[] = [
  // 연락·응대
  [Mail, /메일|회신|수신함|\be-?mail|\bgmail|\binbox/gi],
  [Headset, /민원|상담|고객 ?응대|고객 ?센터|콜센터|문의|불만|VOC|\bsupport/gi],
  [Phone, /전화|통화|문자 ?메시지|SMS/gi],
  [MessageSquare, /메신저|채팅|슬랙|카카오톡|카톡|\bslack|\bchat/gi],
  [Languages, /번역|통역|영문|영어|일본어|중국어|다국어|외국어|\btranslat/gi],
  // 돈·금융
  [TrendingUp, /환율|금리|시장|시황|시세|증시|주식|채권|펀드|투자|외환|환전|\bmarket|\bstock/gi],
  [Landmark, /여신|대출|융자|은행|\bloan|\bbank/gi],
  [PiggyBank, /예금|적금|저축|청약/g],
  [CreditCard, /카드|결제|\bpayment/gi],
  [Umbrella, /보험|보장/g],
  [Receipt, /영수증|경비|정산|지출|출장비|여비|비용|예산|결산|회계|세금|세무|부가세|세금계산서|\bexpense|\bbudget|\binvoice/gi],
  [Wallet, /급여|연봉|월급|퇴직금|수당|\bpayroll/gi],
  [Calculator, /계산|(?<![가-힣])이자|이자율|수수료|상환액|\bcalculat/gi],
  // 법·위험
  [ShieldCheck, /준법|컴플라이언스|보안|내부 ?통제|자금 ?세탁|AML|\bcompliance|\bsecurity/gi],
  [ShieldAlert, /리스크|위험|이상 ?거래|사기|부정 ?(?:사용|거래)|연체|부실|\brisk|\bfraud/gi],
  [Lock, /개인정보|기밀|암호화|비식별|\bprivacy/gi],
  [Scale, /법령|법률|법무|소송|판례|규제|\blegal|\blaw\b/gi],
  [Signature, /계약|약관|조항|협약|서명|\bcontract/gi],
  [House, /부동산|주택|전세|월세|임대|아파트|모기지/g],
  [Handshake, /영업(?![점일])|제휴|파트너|협상|\bsales/gi],
  // 사람·회사 생활
  [UserPlus, /채용|면접|이력서|입사|온보딩|신입|\brecruit|\bhiring/gi],
  [NotebookPen, /회의록|메모|노트|일지|\bminutes|\bnote/gi],
  [GraduationCap, /교육|연수|학습|퀴즈|강의|자격증|\btraining|\blearn/gi],
  [TreePalm, /휴가|연차|휴직|\bvacation/gi],
  [HeartPulse, /건강|복지|의료|병원|\bhealth/gi],
  [Plane, /출장(?!비)|여행|항공|숙박|\btravel|\btrip\b/gi],
  [Utensils, /식당|맛집|점심|식단|메뉴 ?추천|회식/g],
  [Gift, /행사|이벤트|경조사|기념일|생일|선물/g],
  [CloudSun, /날씨|기상|\bweather/gi],
  // 날짜·할 일
  [CalendarDays, /일정|스케줄|캘린더|영업일|날짜|예약|\bschedul|\bcalendar/gi],
  [AlarmClock, /만기|기한|마감|리마인더|\bdeadline|\breminder/gi],
  [ListChecks, /할 ?일|체크 ?리스트|\bto-?do|\bchecklist/gi],
  [Target, /목표|성과|KPI|OKR/gi],
  // 글·자료
  [BookOpen, /내규|규정|지침|매뉴얼|사규|정책|가이드|용어|편람|\bpolic(?:y|ies)|\bmanual|\bguide/gi],
  [FileCheck, /서류|증빙|구비|제출물/g],
  [FilePenLine, /의견서|품의|기안|제안서|공문|신청서|양식|서식/g],
  [Newspaper, /뉴스|동향|기사|언론|신문|보도|카드뉴스|\bnews/gi],
  [ChartColumn, /실적|매출|통계|지표|\bstatistic|\banalytics/gi],
  [Table, /엑셀|스프레드시트|시트|\bexcel|\bsheet/gi],
  [Mic, /녹취|녹음|음성|받아쓰기|\bvoice|\baudio/gi],
  [Video, /영상|유튜브|\bvideo/gi],
  [Image, /이미지|사진|\bimage|\bphoto/gi],
  [Palette, /디자인|포스터|배너|\bdesign/gi],
  [Megaphone, /마케팅|홍보|광고|캠페인|\bmarketing/gi],
  [Lightbulb, /아이디어|기획(?!부|팀)|브레인스토밍|\bidea/gi],
  // 물건·전산
  [ShoppingCart, /구매|발주|비품|쇼핑|견적/g],
  [Package, /재고|상품|제품|\binventory|\bproduct\b/gi],
  [Truck, /배송|물류|택배|\bdelivery/gi],
  [Factory, /생산(?!성)|제조|공장|설비/g],
  [Car, /차량|자동차|주차/g],
  [Leaf, /ESG|탄소|친환경|에너지/gi],
  [Code, /개발|코드|코딩|프로그래밍|SQL|\bcod(?:e|ing)\b/gi],
  [Server, /전산|서버|시스템|장애|IT ?(?:지원|헬프)|\bserver/gi],
  // 누구·어디 (설명에서는 꾸미는 말일 때가 많아 맨 뒤에 둔다)
  [Building2, /담보|감정 ?평가|거래처|기업|법인|협력사|\bcompany/gi],
  [Globe, /해외|글로벌|국제|수출|수입 ?(?:신고|통관|업체)|무역|송금|웹 ?검색|인터넷|\bglobal|\bweb\b/gi],
  [MapPin, /지점|영업점|위치|방문|주소/g],
  [Users, /인사(?!이트|말)|직원|조직|고객|회의|미팅|\bmeeting|\bcustomer|\bHR\b/gi],
]

// 무엇을 해 주는지 (어느 주제에나 붙는 말)
const ACTION: Rule[] = [
  [ScrollText, /요약|간추|줄거리|\bsummar/gi],
  [GitCompareArrows, /비교|대조|차이|\bcompar/gi],
  [ScanText, /추출|판독|스캔|인식|OCR|\bextract/gi],
  [ClipboardCheck, /검토|심사|승인|결재|점검|감사(?!합|드|인사|해)|확인서|\breview|\baudit/gi],
  [Presentation, /보고|브리핑|발표|\breport|\bbriefing/gi],
  [ChartColumn, /분석|집계|추이|\banaly/gi],
  [Gauge, /평가|등급|점수|한도|\bscor/gi],
  [Search, /검색|찾기|조사|리서치|조회|탐색|\bsearch|\bresearch|\bfind/gi],
  [ThumbsUp, /추천|\brecommend/gi],
  [Tags, /분류|태그|\bclassif/gi],
  [Bell, /알림|공지|통보|\balert|\bnotif/gi],
  [MessageCircleQuestion, /질문|질의|답변|응답|FAQ|Q ?& ?A/gi],
  [Workflow, /자동화|워크플로|\bautomat|\bworkflow/gi],
  [Database, /데이터|\bdata/gi],
  [FolderOpen, /드라이브|폴더|파일|보관|\bdrive\b|\bfolder/gi],
  [FileSearch, /문서|자료|\bdocument/gi],
]

// 이것만으로는 무슨 일인지 모르는 말
const BROAD: Rule[] = [
  [PenLine, /초안|작성|글쓰기|문구|교정|\bdraft|\bwrit/gi],
  [Briefcase, /도우미|비서|업무|어시스턴트|\bassistant|\bhelper/gi],
]

// 맨 뒤에 나온 낱말의 그림. 같은 자리에서 끝나면 긴 낱말이 먼저 ('카드뉴스' 는 카드가 아니라 뉴스)
function byLast(text: string, rules: Rule[]) {
  let best: { icon: LucideIcon; end: number; size: number } | undefined
  for (const [icon, words] of rules) for (const m of text.matchAll(words)) {
    const end = m.index + m[0].length
    if (!best || end > best.end || (end === best.end && m[0].length > best.size)) best = { icon, end, size: m[0].length }
  }
  return best?.icon
}

// 서로 다른 낱말이 가장 많이 나온 묶음의 그림. 같으면 위에 적힌 묶음
function byCount(text: string, rules: Rule[]) {
  let best: { icon: LucideIcon; count: number } | undefined
  for (const [icon, words] of rules) {
    const count = new Set(Array.from(text.matchAll(words), (m) => m[0].toLowerCase())).size
    if (count > (best?.count ?? 0)) best = { icon, count }
  }
  return best?.icon
}

export function agentGlyph(name: string | null | undefined, description?: string | null): LucideIcon {
  const title = name ?? '', about = description ?? ''
  return byLast(title, SUBJECT) ?? byLast(title, ACTION) ?? byCount(about, SUBJECT) ?? byCount(about, ACTION) ?? byLast(title, BROAD) ?? Bot
}

// 이름만 아는 화면(대화·워크플로)용: 에이전트 목록에서 설명을 찾아 목록 화면과 같은 그림이 나오게 한다.
// 목록에 없으면(기본 도우미·지워진 에이전트) 이름만 본다.
export function useAgentGlyph() {
  const home = useQuery({ queryKey: ['agents', 'home'], queryFn: api.agents.home })
  return (id: number | null | undefined, name: string | null | undefined) =>
    agentGlyph(name, id == null ? null : Object.values(home.data ?? {}).flat().find((a) => a.id === id)?.description)
}
