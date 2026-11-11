// 화면 라이브러리(Preact + htm, 빌드 단계 없음). 모든 모듈은 여기서 가져다 쓴다.
export {
  h, html, render, Component, createContext,
  useState, useReducer, useEffect, useLayoutEffect, useRef, useMemo, useCallback, useContext,
} from '../vendor/htm-preact-standalone.module.js';

export const cx = (...parts) => parts.flat().filter(Boolean).join(' ');
