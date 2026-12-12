// One non-activating candidate row owned by the text service's UI thread.
#include <functional>

class CandidateBubble {
    HWND window = nullptr;
    HFONT font = nullptr;
    int dpi = 0, hover = -1, pressed = -1;
    size_t candidateCount=0;
    std::vector<RECT> boxes;
    std::vector<std::wstring> labels;
    COLORREF colors[6] = {};
    int px(int n) const { return MulDiv(n, dpi, 96); }
    int hit(POINT p) const {
        for (size_t i=0; i<boxes.size(); ++i)
            if (PtInRect(&boxes[i],p)) return int(i);
        return -1;
    }
    void paint() {
        PAINTSTRUCT ps{};
        HDC dc=BeginPaint(window,&ps);
        RECT client{}; GetClientRect(window,&client);
        HBRUSH bg=CreateSolidBrush(colors[0]), border=CreateSolidBrush(colors[3]);
        FillRect(dc,&client,border);
        RECT inside=client; InflateRect(&inside,-1,-1);
        HRGN inner=CreateRoundRectRgn(inside.left,inside.top,inside.right+1,inside.bottom+1,px(14),px(14));
        FillRgn(dc,inner,bg); DeleteObject(inner);
        auto oldFont=SelectObject(dc,font);
        SetBkMode(dc,TRANSPARENT);
        for (size_t i=0; i<boxes.size(); ++i) {
            RECT r=boxes[i];
            bool hot=int(i)==hover;
            {
                HBRUSH fill=CreateSolidBrush(colors[hot?4:1]);
                HPEN pen=CreatePen(PS_SOLID,1,colors[3]);
                auto prevBrush=SelectObject(dc,fill), prevPen=SelectObject(dc,pen);
                RoundRect(dc,r.left,r.top,r.right,r.bottom,px(8),px(8));
                SelectObject(dc,prevPen); SelectObject(dc,prevBrush);
                DeleteObject(fill); DeleteObject(pen);
            }
            SetTextColor(dc,colors[hot?5:2]);
            InflateRect(&r,-px(4),0);
            DrawTextW(dc,labels[i].c_str(),-1,&r,DT_SINGLELINE|DT_CENTER|DT_VCENTER|DT_END_ELLIPSIS|DT_NOPREFIX);
        }
        SelectObject(dc,oldFont); DeleteObject(border); DeleteObject(bg);
        EndPaint(window,&ps);
    }
    static LRESULT CALLBACK proc(HWND h, UINT msg, WPARAM wp, LPARAM lp) {
        auto self=reinterpret_cast<CandidateBubble*>(GetWindowLongPtrW(h,GWLP_USERDATA));
        if (msg==WM_NCCREATE) {
            self=static_cast<CandidateBubble*>(reinterpret_cast<CREATESTRUCTW*>(lp)->lpCreateParams);
            SetWindowLongPtrW(h,GWLP_USERDATA,reinterpret_cast<LONG_PTR>(self));
        }
        if (!self) return DefWindowProcW(h,msg,wp,lp);
        POINT p{short(LOWORD(lp)),short(HIWORD(lp))};
        switch (msg) {
        case WM_APP+391:
            if (self->panelChoice) self->panelChoice(unsigned(wp));
            return 0;
        case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
        case WM_ERASEBKGND: return 1;
        case WM_PAINT: self->paint(); return 0;
        case WM_MOUSEMOVE: {
            int i=self->hit(p);
            SetCursor(LoadCursorW(nullptr,i>=0?IDC_HAND:IDC_ARROW));
            if (self->hover!=i) { self->hover=i; InvalidateRect(h,nullptr,FALSE); }
            TRACKMOUSEEVENT track{sizeof(track),TME_LEAVE,h,0}; TrackMouseEvent(&track);
            return 0;
        }
        case WM_MOUSELEAVE: self->hover=-1; InvalidateRect(h,nullptr,FALSE); return 0;
        case WM_LBUTTONDOWN: self->pressed=self->hit(p); return 0;
        case WM_LBUTTONUP: {
            int i=self->hit(p), down=self->pressed; self->pressed=-1;
            if (i>=0 && i==down) {
                if (size_t(i)<self->candidateCount && self->choose) self->choose(size_t(i));
                else if (self->turn) self->turn(size_t(i)>self->candidateCount);
            }
            return 0;
        }
        }
        return DefWindowProcW(h,msg,wp,lp);
    }
public:
    std::function<void(bool)> turn;
    std::function<void(unsigned)> panelChoice;
    HWND ensureWindow() {
        if (!window) {
            WNDCLASSW wc{}; wc.hInstance=module; wc.lpfnWndProc=proc;
            wc.lpszClassName=L"DesktopAssistant.Candidates.14";
            RegisterClassW(&wc);
            window=CreateWindowExW(WS_EX_TOOLWINDOW|WS_EX_TOPMOST|WS_EX_NOACTIVATE,
                wc.lpszClassName,L"",WS_POPUP,0,0,0,0,nullptr,nullptr,module,this);
        }
        return window;
    }
    std::function<void(size_t)> choose;
    void hide() {
        hover=pressed=-1;
        if (window) ShowWindow(window,SW_HIDE);
    }
    ~CandidateBubble() {
        if (window) DestroyWindow(window);
        if (font) DeleteObject(font);
        UnregisterClassW(L"DesktopAssistant.Candidates.14",module);
    }
    void palette(const std::wstring &value) {
        unsigned rgb[6]={0xffffff,0xf8faf4,0x192c2c,0xd4dcd4,0xe6f2d1,0x34514b};
        swscanf_s(value.c_str(),L"%6x %6x %6x %6x %6x %6x",&rgb[0],&rgb[1],&rgb[2],&rgb[3],&rgb[4],&rgb[5]);
        for (int i=0;i<6;++i) colors[i]=RGB(rgb[i]>>16,(rgb[i]>>8)&255,rgb[i]&255);
    }
    void show(RECT caret, const std::vector<std::wstring> &words,size_t offset) {
        if (words.empty() || offset>=words.size() || caret.bottom<=caret.top) { hide(); return; }
        ensureWindow();
        if (!window) return;
        int currentDpi=GetDpiForWindow(GetForegroundWindow());
        if (currentDpi<=0) currentDpi=96;
        if (dpi!=currentDpi) {
            dpi=currentDpi;
            if (font) DeleteObject(font);
            font=CreateFontW(-px(14),0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,CLEARTYPE_QUALITY,DEFAULT_PITCH,L"Microsoft YaHei UI");
        }
        MONITORINFO m{sizeof(m)};
        GetMonitorInfoW(MonitorFromRect(&caret,MONITOR_DEFAULTTONEAREST),&m);
        labels.clear();
        for (size_t i=offset;i<std::min(offset+9,words.size());++i)
            labels.push_back(std::to_wstring(i-offset+1)+L" "+words[i]);
        candidateCount=labels.size();
        if (words.size()>9) { labels.push_back(L"−"); labels.push_back(L"+"); }
        HDC dc=GetDC(window); auto old=SelectObject(dc,font);
        int left=px(4), gap=px(3);
        int available=m.rcWork.right-m.rcWork.left-2*left;
        boxes.clear();
        for (size_t i=0;i<labels.size();++i) {
            SIZE s{}; GetTextExtentPoint32W(dc,labels[i].data(),int(labels[i].size()),&s);
            int remaining=int(labels.size()-i);
            int width=std::min<int>({int(s.cx)+px(14),px(160),(available-gap*(remaining-1))/remaining});
            boxes.push_back({left,px(4),left+width,px(30)});
            available-=width+gap; left+=width+gap;
        }
        SelectObject(dc,old); ReleaseDC(window,dc);
        int width=boxes.back().right+px(4), height=px(34);
        int x=std::clamp<int>(caret.left,m.rcWork.left,m.rcWork.right-width);
        int y=caret.bottom+px(2);
        if (y+height>m.rcWork.bottom) y=std::max<int>(m.rcWork.top,caret.top-height-px(2));
        HRGN outline=CreateRoundRectRgn(0,0,width+1,height+1,px(16),px(16));
        if (outline && !SetWindowRgn(window,outline,FALSE)) DeleteObject(outline);
        SetWindowPos(window,HWND_TOPMOST,x,y,width,height,SWP_SHOWWINDOW|SWP_NOACTIVATE);
        InvalidateRect(window,nullptr,FALSE);
    }
};
