import{j as t,P as x,r as S}from"./iframe-QO6jrbb-.js";import{m as T}from"./mock-sidebar-data-BfMJ11dv.js";import"./index-B5_6W9FJ.js";import"./api-context-DcWXrfwi.js";import{S as g}from"./SidebarContent-BVq-kQwC.js";import"./themeStore-FwBWdZH0.js";import{D as m}from"./DesktopLayout-iu0iV19V.js";import"./preload-helper-PPVm8Dsz.js";import"./index-BhdXGvcT.js";import"./createLucideIcon-nEa-gigr.js";import"./utils-DFkqoX9a.js";import"./bundle-mjs-Bbg69IUi.js";import"./messages-0ssFUBYB.js";import"./dropdown-menu-DNWzhyDq.js";import"./index-CxwIt4Ym.js";import"./index-D4m916Bj.js";import"./index-B7KV45px.js";import"./index-CoJ2IKVJ.js";import"./index-C9DJVx4M.js";import"./index-DEhZuMnc.js";import"./chevron-right-C9QyYwmN.js";import"./check-CSSyNE2K.js";import"./editable-chat-list-BgXXzsDV.js";import"./button-aaDHla0B.js";import"./index-BP1BFjtu.js";import"./dialog-CBVgAxk9.js";import"./index-C8rTa6yy.js";import"./x-D9IC97OC.js";import"./content-locale-CxMz-2JN.js";import"./plus-DatNCiq9.js";import"./log-out-DEazyF8T.js";import"./chevron-down-DYsYXTsT.js";import"./settings-CSH4C2m9.js";import"./circle-check-D5jiQ31o.js";import"./clock-CDKB2cNF.js";import"./middleware-3xuusGPK.js";import"./chevron-left-CMruaw1s.js";const{expect:c,fn:n,within:h}=__STORYBOOK_MODULE_TEST__,et={title:"Shells/desktop/DesktopLayout",component:m,parameters:{layout:"fullscreen"},args:{sidebar:t.jsx(g,{...T}),sidebarOpen:!0,onToggleSidebar:n(),onBack:n(),onForward:n(),children:null},render:function(e){const[d,l]=S.useState(e.sidebarOpen);return t.jsx(m,{...e,sidebarOpen:d,onToggleSidebar:()=>l(u=>!u),children:t.jsx("div",{className:"p-8 text-sm text-muted-foreground",children:"本文"})})}},o={args:{title:"Attention機構の直感的な理解"}},i={args:{sidebarOpen:!1}},a={decorators:[r=>t.jsx(x,{dir:"rtl",children:t.jsx("div",{dir:"rtl",children:t.jsx(r,{})})})]},p="Transformer の Self-Attention で、Query・Key・Value の行列をどう計算し、スケーリングとソフトマックスを経て出力を得るかを、具体的な数値の例で一つずつ確かめたい",s={args:{title:p},decorators:[r=>t.jsx("div",{className:"w-[720px]",children:t.jsx(r,{})})],play:async({canvasElement:r})=>{const e=h(r).getByText(p);await c(e.scrollWidth).toBeGreaterThan(e.clientWidth),await c(e).toHaveAttribute("title",p)}};o.parameters={...o.parameters,docs:{...o.parameters?.docs,source:{originalSource:`{
  args: {
    title: 'Attention機構の直感的な理解'
  }
}`,...o.parameters?.docs?.source}}};i.parameters={...i.parameters,docs:{...i.parameters?.docs,source:{originalSource:`{
  args: {
    sidebarOpen: false
  }
}`,...i.parameters?.docs?.source}}};a.parameters={...a.parameters,docs:{...a.parameters?.docs,source:{originalSource:`{
  decorators: [Story => <DirectionProvider dir="rtl">
        <div dir="rtl">
          <Story />
        </div>
      </DirectionProvider>]
}`,...a.parameters?.docs?.source}}};s.parameters={...s.parameters,docs:{...s.parameters?.docs,source:{originalSource:`{
  args: {
    title: LONG_TITLE
  },
  decorators: [Story => <div className="w-[720px]">
        <Story />
      </div>],
  play: async ({
    canvasElement
  }) => {
    const title = within(canvasElement).getByText(LONG_TITLE);
    await expect(title.scrollWidth).toBeGreaterThan(title.clientWidth);
    await expect(title).toHaveAttribute('title', LONG_TITLE);
  }
}`,...s.parameters?.docs?.source}}};const ot=["SidebarOpen","SidebarClosed","RightToLeft","LongTitle"];export{s as LongTitle,a as RightToLeft,i as SidebarClosed,o as SidebarOpen,ot as __namedExportsOrder,et as default};
