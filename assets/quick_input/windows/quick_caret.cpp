#define NOMINMAX
#include <windows.h>
#include <oleacc.h>
#include <UIAutomation.h>
#include <wrl/client.h>
#include <cmath>
using Microsoft::WRL::ComPtr;

static bool rangeRect(IUIAutomationTextRange *range, RECT &rect) {
    SAFEARRAY *bounds=nullptr;
    if (FAILED(range->GetBoundingRectangles(&bounds)) || !bounds) return false;
    double *v=nullptr;
    bool found=false;
    if (bounds->rgsabound[0].cElements>=4 && SUCCEEDED(SafeArrayAccessData(bounds,reinterpret_cast<void**>(&v)))) {
        if (v[3]>0) {
            rect={LONG(floor(v[0])),LONG(floor(v[1])),LONG(ceil(v[0]+v[2])),LONG(ceil(v[1]+v[3]))};
            found=true;
        }
        SafeArrayUnaccessData(bounds);
    }
    SafeArrayDestroy(bounds);
    return found;
}

static bool readCaret(const GUITHREADINFO &info, RECT &rect) {
    if (info.hwndCaret && info.rcCaret.bottom > info.rcCaret.top) {
        rect = info.rcCaret;
        MapWindowPoints(info.hwndCaret, nullptr, reinterpret_cast<POINT*>(&rect), 2);
        return true;
    }
    ComPtr<IAccessible> acc;
    if (info.hwndFocus && SUCCEEDED(AccessibleObjectFromWindow(info.hwndFocus, OBJID_CARET, IID_PPV_ARGS(&acc)))) {
        VARIANT self{}; self.vt = VT_I4; self.lVal = CHILDID_SELF;
        LONG x, y, w, h;
        VARIANT state{};
        acc->get_accState(self,&state);
        bool hidden=state.vt==VT_I4 && (state.lVal&(STATE_SYSTEM_INVISIBLE|STATE_SYSTEM_OFFSCREEN));
        VariantClear(&state);
        if (!hidden && acc->accLocation(&x,&y,&w,&h,self)==S_OK && h>0) {
            rect = {x,y,x+w,y+h};
            return true;
        }
    }
    ComPtr<IUIAutomation> automation;
    ComPtr<IUIAutomationElement> element;
    ComPtr<IUIAutomationTextPattern2> pattern;
    ComPtr<IUIAutomationTextRange> range;
    BOOL active=FALSE;
    if (FAILED(CoCreateInstance(CLSID_CUIAutomation,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&automation))) ||
        FAILED(automation->GetFocusedElement(&element)) || !element) return false;
    if (SUCCEEDED(element->GetCurrentPatternAs(UIA_TextPattern2Id,IID_PPV_ARGS(&pattern))) && pattern) {
        if (FAILED(pattern->GetCaretRange(&active,&range)) || !active) range.Reset();
    }
    if (!range) {
        ComPtr<IUIAutomationTextPattern> text;
        ComPtr<IUIAutomationTextRangeArray> selection;
        int count=0;
        if (FAILED(element->GetCurrentPatternAs(UIA_TextPatternId,IID_PPV_ARGS(&text))) || !text ||
            FAILED(text->GetSelection(&selection)) || !selection ||
            FAILED(selection->get_Length(&count)) || count!=1 ||
            FAILED(selection->GetElement(0,&range)) || !range) return false;
        VARIANT readonly{};
        range->GetAttributeValue(UIA_IsReadOnlyAttributeId,&readonly);
        bool writable=readonly.vt==VT_BOOL && readonly.boolVal==VARIANT_FALSE;
        VariantClear(&readonly);
        if (!writable) return false;
        int span=0;
        if (FAILED(range->CompareEndpoints(TextPatternRangeEndpoint_Start,range.Get(),
                                           TextPatternRangeEndpoint_End,&span)) || span!=0) return false;
    }
    if (range && rangeRect(range.Get(),rect)) return true;
    if (!range) return false;
    // Some providers expose rectangles for characters but none for an empty range.
    int moved=0;
    if (SUCCEEDED(range->MoveEndpointByUnit(TextPatternRangeEndpoint_End,TextUnit_Character,1,&moved))
        && moved && rangeRect(range.Get(),rect)) {
        rect.right=rect.left;
        return true;
    }
    if (SUCCEEDED(range->MoveEndpointByUnit(TextPatternRangeEndpoint_Start,TextUnit_Character,-1,&moved))
        && moved && rangeRect(range.Get(),rect)) {
        rect.left=rect.right;
        return true;
    }
    return false;
}

extern "C" __declspec(dllexport) BOOL __cdecl LocateCaret(HWND target, RECT *rect, MONITORINFOEXW *monitor) {
    GUITHREADINFO info{sizeof(info)};
    if (!target || target!=GetForegroundWindow() || !GetGUIThreadInfo(0,&info)) return FALSE;
    HRESULT init=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
    if (FAILED(init)) return FALSE;
    bool found=readCaret(info,*rect);
    CoUninitialize();
    if (!found || target!=GetForegroundWindow()) return FALSE;
    RECT window{};
    if (!GetWindowRect(target,&window) || rect->left<window.left || rect->left>=window.right ||
        rect->bottom<=window.top || rect->top>=window.bottom) return FALSE;
    HMONITOR screen=MonitorFromRect(rect,MONITOR_DEFAULTTONULL);
    monitor->cbSize=sizeof(*monitor);
    return screen && GetMonitorInfoW(screen,monitor);
}
