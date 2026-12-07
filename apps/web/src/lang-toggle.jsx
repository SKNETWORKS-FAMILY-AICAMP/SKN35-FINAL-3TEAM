import React from 'react';
import { Languages } from 'lucide-react';
import { getLang, setLang } from './i18n';

// 한국어 ↔ English 전환 버튼 (위쪽 줄·로그인 화면). 지금 언어의 반대를 글자로 보여 준다.
export default function LangToggle({ className = '' }) {
  const en = getLang() === 'en';
  const label = en ? '한국어로 보기' : 'Switch to English';
  return <button type="button" className={'theme-toggle lang-toggle ' + className} onClick={() => setLang(en ? 'ko' : 'en')}
    aria-label={label} title={label}>
    <Languages size={15} /><span>{en ? '한' : 'EN'}</span></button>;
}
