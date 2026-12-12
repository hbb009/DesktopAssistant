// Windows TSF frontend. Composition is local to the active text context.
#define NOMINMAX
#include <windows.h>
#include <msctf.h>
#include <oleacc.h>
#include <cctype>
#include <initguid.h>
#include <inputscope.h>
#include <wrl.h>
#include <algorithm>
#include <string>
#include <vector>

using namespace Microsoft::WRL;
using Classic = RuntimeClassFlags<ClassicCom>;
// Separate COM identity from the original frontend: running TSF clients can
// keep its class factory cached even after InprocServer32 has been updated.
const GUID serviceId = {0x9bd44862,0xf05e,0x4530,{0x97,0xf5,0x7c,0xc6,0xc3,0x24,0x99,0x41}};
const GUID profileId = {0xc02c1b48,0xe424,0x4ce8,{0xae,0xb9,0xdf,0xa8,0xa5,0xb9,0x05,0xc7}};
constexpr LANGID language = 0x0409;
static HMODULE module;
static bool assistantProcess;

static HRESULT profiles(ITfInputProcessorProfileMgr **result) {
    return CoCreateInstance(CLSID_TF_InputProcessorProfiles, nullptr, CLSCTX_INPROC_SERVER,
                            IID_PPV_ARGS(result));
}

extern "C" HRESULT WINAPI Capture(TF_INPUTPROCESSORPROFILE *saved) {
    assistantProcess = true;
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    HRESULT hr = profiles(&mgr);
    if (FAILED(hr)) return hr;
    hr = mgr->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD, saved);
    DWORD thread = GetWindowThreadProcessId(GetForegroundWindow(), nullptr);
    HKL hkl = GetKeyboardLayout(thread);
    LANGID foregroundLang = LOWORD(reinterpret_cast<UINT_PTR>(hkl));
    bool own = SUCCEEDED(hr) && saved->clsid==serviceId && saved->guidProfile==profileId;
    if (FAILED(hr) || !saved->dwProfileType || own ||
        (hkl && (saved->langid!=foregroundLang ||
         (saved->dwProfileType==TF_PROFILETYPE_KEYBOARDLAYOUT && saved->hkl!=hkl)))) {
        if (!hkl) return E_FAIL;
        if (own && foregroundLang==language)
            hkl=LoadKeyboardLayoutW(L"00000409",0);
        if (!hkl) return E_FAIL;
        // When Windows keeps layouts per window, prefer the active TIP for the foreground language.
        ComPtr<IEnumTfInputProcessorProfiles> list;
        if (!own && SUCCEEDED(mgr->EnumProfiles(foregroundLang,&list)) && list) {
            TF_INPUTPROCESSORPROFILE candidate{};
            ULONG fetched=0;
            while (list->Next(1,&candidate,&fetched)==S_OK) {
                if (candidate.dwProfileType==TF_PROFILETYPE_INPUTPROCESSOR &&
                    candidate.catid==GUID_TFCAT_TIP_KEYBOARD && candidate.clsid!=serviceId &&
                    (candidate.dwFlags & TF_IPP_FLAG_ACTIVE)) {
                    *saved=candidate;
                    return S_OK;
                }
            }
        }
        *saved = {};
        saved->dwProfileType = TF_PROFILETYPE_KEYBOARDLAYOUT;
        saved->langid = LOWORD(reinterpret_cast<UINT_PTR>(hkl));
        saved->hkl = hkl;
    }
    return S_OK;
}

extern "C" HRESULT WINAPI SwitchProfile(const TF_INPUTPROCESSORPROFILE *saved) {
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    HRESULT hr = profiles(&mgr);
    if (FAILED(hr)) return hr;
    LANGID wanted = saved ? saved->langid : language;
    ComPtr<ITfInputProcessorProfiles> languages;
    hr = mgr.As(&languages);
    if (FAILED(hr)) return hr;
    LANGID current = 0;
    hr = languages->GetCurrentLanguage(&current);
    if (FAILED(hr)) return hr;
    if (current != wanted) {
        hr = languages->ChangeCurrentLanguage(wanted);
        if (hr != S_OK) return hr;
    }
    if (saved && saved->dwProfileType == TF_PROFILETYPE_KEYBOARDLAYOUT)
        return mgr->ActivateProfile(saved->dwProfileType, wanted, GUID_NULL, GUID_NULL,
                                    saved->hkl, TF_IPPMF_FORSESSION);
    return mgr->ActivateProfile(TF_PROFILETYPE_INPUTPROCESSOR, wanted,
                                saved ? saved->clsid : serviceId,
                                saved ? saved->guidProfile : profileId, nullptr,
                                TF_IPPMF_FORSESSION | TF_IPPMF_ENABLEPROFILE);
}

// S_OK = this profile is enabled in the user's language list, S_FALSE = it is not.
// The host calls this before SwitchProfile so it can restore the same state afterwards.
extern "C" HRESULT WINAPI QuickProfileEnabled() {
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    HRESULT hr = profiles(&mgr);
    if (FAILED(hr)) return hr;
    ComPtr<ITfInputProcessorProfiles> languages;
    hr = mgr.As(&languages);
    if (FAILED(hr)) return hr;
    BOOL enabled = FALSE;
    hr = languages->IsEnabledLanguageProfile(serviceId, language, profileId, &enabled);
    if (FAILED(hr)) return hr;
    return enabled ? S_OK : S_FALSE;
}

// SwitchProfile enables the profile (TF_IPPMF_ENABLEPROFILE); this undoes that so the
// "English (US) - quick input" entry does not stay in the input switcher after turning off.
// Does nothing (S_FALSE) while the profile is still the active one.
extern "C" HRESULT WINAPI DisableQuickProfile() {
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    HRESULT hr = profiles(&mgr);
    if (FAILED(hr)) return hr;
    ComPtr<ITfInputProcessorProfiles> languages;
    hr = mgr.As(&languages);
    if (FAILED(hr)) return hr;
    TF_INPUTPROCESSORPROFILE active{};
    if (SUCCEEDED(mgr->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD, &active)) &&
        active.dwProfileType == TF_PROFILETYPE_INPUTPROCESSOR && active.clsid == serviceId &&
        active.guidProfile == profileId) return S_FALSE;
    return languages->EnableLanguageProfile(serviceId, language, profileId, FALSE);
}

// ---- Per-thread switching -------------------------------------------------
// ActivateProfile(TF_IPPMF_FORSESSION) from the host only changes the host's own
// thread; the app the user is typing in keeps its old keyboard. The host therefore
// installs a WH_GETMESSAGE hook on that app's UI thread and posts a private message;
// the hook runs inside that thread and switches it (and restores it afterwards).
static UINT switchMessage() {
    static UINT message = RegisterWindowMessageW(L"DesktopAssistant.QuickInput.ThreadSwitch");
    return message;
}
constexpr LPARAM switchTag = 0x51494E50;
static thread_local TF_INPUTPROCESSORPROFILE threadSaved{};
static thread_local bool threadHasSaved = false;
extern "C" HRESULT WINAPI SwitchProfile(const TF_INPUTPROCESSORPROFILE *saved);

static void switchThisThread(bool on) {
    HRESULT init = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    {
        ComPtr<ITfInputProcessorProfileMgr> mgr;
        if (SUCCEEDED(profiles(&mgr))) {
            TF_INPUTPROCESSORPROFILE current{};
            bool ours = SUCCEEDED(mgr->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD, &current)) &&
                current.dwProfileType == TF_PROFILETYPE_INPUTPROCESSOR &&
                current.clsid == serviceId && current.guidProfile == profileId;
            if (on) {
                if (!ours) {
                    threadSaved = current;
                    if (threadSaved.dwProfileType == TF_PROFILETYPE_KEYBOARDLAYOUT && !threadSaved.hkl)
                        threadSaved.hkl = GetKeyboardLayout(0);
                    threadHasSaved = threadSaved.dwProfileType != 0;
                }
                HRESULT hr = SwitchProfile(nullptr);
                // 诊断：仅当 %TEMP%\qi_hook.log 已存在时追加一行。
                wchar_t path[MAX_PATH]; DWORD n = GetTempPathW(MAX_PATH, path);
                if (n && n < MAX_PATH - 16) {
                    wcscat_s(path, L"qi_hook.log");
                    HANDLE file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                                              OPEN_EXISTING, 0, nullptr);
                    if (file != INVALID_HANDLE_VALUE) {
                        TF_INPUTPROCESSORPROFILE after{};
                        mgr->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD, &after);
                        char line[160]; DWORD written = 0;
                        int len = sprintf_s(line, "pid=%lu tid=%lu ours=%d saved=%lu hr=%08lX after=%lu %d\r\n",
                            GetCurrentProcessId(), GetCurrentThreadId(), ours ? 1 : 0, threadSaved.dwProfileType,
                            (unsigned long)hr, after.dwProfileType, after.clsid == serviceId ? 1 : 0);
                        WriteFile(file, line, len, &written, nullptr);
                        CloseHandle(file);
                    }
                }
            } else if (ours) {
                mgr->DeactivateProfile(TF_PROFILETYPE_INPUTPROCESSOR, language, serviceId, profileId,
                                       nullptr, TF_IPPMF_FORSESSION);
                if (threadHasSaved) SwitchProfile(&threadSaved);
                threadHasSaved = false;
            }
        }
    }
    if (SUCCEEDED(init)) CoUninitialize();
}

extern "C" LRESULT CALLBACK QuickThreadHook(int code, WPARAM wp, LPARAM lp) {
    if (code == HC_ACTION && wp == PM_REMOVE && lp) {
        MSG *msg = reinterpret_cast<MSG*>(lp);
        if (msg->message == switchMessage() && msg->lParam == switchTag) {
            switchThisThread(msg->wParam != 0);
            msg->message = WM_NULL;
        }
    }
    return CallNextHookEx(nullptr, code, wp, lp);
}

static std::vector<std::pair<DWORD, HHOOK>> threadHooks;

// Host side: switch the thread that owns hwnd (on=TRUE: to quick input, FALSE: back).
extern "C" HRESULT WINAPI SwitchWindowThread(HWND hwnd, BOOL on) {
    DWORD pid = 0;
    DWORD tid = hwnd ? GetWindowThreadProcessId(hwnd, &pid) : 0;
    if (!tid) return E_INVALIDARG;
    if (pid == GetCurrentProcessId()) return S_FALSE;
    auto found = std::find_if(threadHooks.begin(), threadHooks.end(),
                              [tid](const auto &item) { return item.first == tid; });
    if (found == threadHooks.end()) {
        HHOOK hook = SetWindowsHookExW(WH_GETMESSAGE, QuickThreadHook, module, tid);
        if (!hook) return HRESULT_FROM_WIN32(GetLastError());
        threadHooks.emplace_back(tid, hook);
    }
    return PostMessageW(hwnd, switchMessage(), on ? 1 : 0, switchTag) ? S_OK
                                                                    : HRESULT_FROM_WIN32(GetLastError());
}

extern "C" HRESULT WINAPI ReleaseThreadHooks() {
    for (auto &item : threadHooks) UnhookWindowsHookEx(item.second);
    threadHooks.clear();
    return S_OK;
}

extern "C" HRESULT WINAPI QuickProfileActive() {
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    HRESULT hr = profiles(&mgr);
    TF_INPUTPROCESSORPROFILE active{};
    if (SUCCEEDED(hr)) hr = mgr->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD, &active);
    if (hr != S_OK) return hr;
    return active.dwProfileType == TF_PROFILETYPE_INPUTPROCESSOR && active.langid == language &&
           active.clsid == serviceId && active.guidProfile == profileId ? S_OK : S_FALSE;
}

// The host publishes a fresh local pipe name and its PID for each enabled session.
// Verify the serving process before sending any composition, and bound each I/O.
static std::wstring lookup(const std::string &code) {
    wchar_t endpoint[96]{};
    DWORD length = sizeof(endpoint);
    if (RegGetValueW(HKEY_CURRENT_USER, L"Software\\DesktopAssistant\\QuickInput",
            L"Endpoint", RRF_RT_REG_SZ, nullptr, endpoint, &length) != ERROR_SUCCESS) return {};
    unsigned long pid = 0;
    if (swscanf_s(endpoint, L"DesktopAssistant.QuickInput.%lu.", &pid) != 1 || !pid) return {};
    std::wstring path = L"\\\\.\\pipe\\";
    HANDLE pipe = CreateFileW((path + endpoint).c_str(), GENERIC_READ | GENERIC_WRITE, 0,
        nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, nullptr);
    if (pipe == INVALID_HANDLE_VALUE) return {};
    ULONG server = 0;
    std::wstring reply;
    if (GetNamedPipeServerProcessId(pipe, &server) && server == pid) {
        OVERLAPPED ov{};
        ov.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        auto transfer = [&](bool write, void *buffer, DWORD size, DWORD &done) {
            ResetEvent(ov.hEvent);
            BOOL ok = write ? WriteFile(pipe, buffer, size, &done, &ov)
                            : ReadFile(pipe, buffer, size, &done, &ov);
            if (ok) return true;
            if (GetLastError() != ERROR_IO_PENDING) return false;
            if (WaitForSingleObject(ov.hEvent, 600) != WAIT_OBJECT_0) CancelIoEx(pipe, &ov);
            return GetOverlappedResult(pipe, &ov, &done, TRUE) != FALSE;
        };
        std::string request = code + "\n";
        DWORD done = 0;
        if (ov.hEvent && transfer(true, request.data(), DWORD(request.size()), done)) {
            char chunk[2048];
            std::string bytes;
            while (bytes.size() < 16384 && transfer(false, chunk, sizeof(chunk), done) && done) {
                bytes.append(chunk, done);
                if (bytes.back() == '\n') {
                    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(),
                                                int(bytes.size()-1), nullptr, 0);
                    reply.resize(n);
                    if (n) MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(),
                                               int(bytes.size()-1), reply.data(), n);
                    break;
                }
            }
        }
        if (ov.hEvent) CloseHandle(ov.hEvent);
    }
    CloseHandle(pipe);
    return reply;
}

#include "candidate_bubble.h"

// The conversion range lives in the target control until a candidate is chosen.
class Preedit final : public RuntimeClass<Classic, ITfCompositionSink, ITfEditSession> {
public:
    ComPtr<ITfComposition> live;
    STDMETHODIMP OnCompositionTerminated(TfEditCookie, ITfComposition*) override {
        live.Reset();
        return S_OK;
    }
    // Cancel only our range, even if TSF grants the write lock after focus changes.
    STDMETHODIMP DoEditSession(TfEditCookie cookie) override {
        ComPtr<ITfComposition> pending;
        pending.Swap(live);
        if (!pending) return S_OK;
        ComPtr<ITfRange> range;
        if (SUCCEEDED(pending->GetRange(&range))) range->SetText(cookie,0,L"",0);
        return pending->EndComposition(cookie);
    }
};

class Edit final : public RuntimeClass<Classic, ITfEditSession, ITfCompositionSink> {
public:
    ComPtr<ITfContext> context;
    std::wstring text;
    RECT caret{};
    ComPtr<ITfRange> replaceRange, writtenRange;
    std::wstring replaceText;
    bool eligible = false;
    bool updating = false;
    ComPtr<Preedit> preedit;
    std::function<void(RECT)> committed;
    STDMETHODIMP OnCompositionTerminated(TfEditCookie, ITfComposition*) override { return S_OK; }
    STDMETHODIMP DoEditSession(TfEditCookie cookie) override {
        TF_SELECTION sel{};
        ULONG fetched = 0;
        if (context->GetSelection(cookie, TF_DEFAULT_SELECTION, 1, &sel, &fetched) != S_OK || !fetched)
            return S_FALSE;
        ComPtr<ITfRange> range;
        range.Attach(sel.range);
        VARIANT scope{};
        if (SUCCEEDED(context->GetAppProperty(GUID_PROP_INPUTSCOPE, &appProperty_)) &&
            SUCCEEDED(appProperty_->GetValue(cookie, range.Get(), &scope))) {
            ComPtr<ITfInputScope> inputScope;
            if (scope.vt == VT_UNKNOWN && scope.punkVal &&
                SUCCEEDED(scope.punkVal->QueryInterface(IID_PPV_ARGS(&inputScope)))) {
                InputScope *values = nullptr;
                UINT count = 0;
                if (SUCCEEDED(inputScope->GetInputScopes(&values, &count))) {
                    for (UINT i=0; i<count; ++i) {
                        if (values[i] == IS_PASSWORD || values[i] == IS_PRIVATE ||
                            values[i] == IS_NUMERIC_PASSWORD || values[i] == IS_NUMERIC_PIN ||
                            values[i] == IS_ALPHANUMERIC_PIN || values[i] == IS_ALPHANUMERIC_PIN_SET) {
                            CoTaskMemFree(values);
                            VariantClear(&scope);
                            return S_FALSE;
                        }
                    }
                    CoTaskMemFree(values);
                }
            }
            VariantClear(&scope);
        }
        eligible = true;
        if (text.empty()) {
            ComPtr<ITfContextView> view;
            BOOL clipped;
            range->Collapse(cookie,sel.style.ase==TF_AE_START ? TF_ANCHOR_START : TF_ANCHOR_END);
            if (SUCCEEDED(context->GetActiveView(&view)) &&
                SUCCEEDED(view->GetTextExt(cookie,range.Get(),&caret,&clipped)) && caret.bottom>caret.top)
                return S_OK; // Insertion points often have zero width.
            caret={};
            GUITHREADINFO info{sizeof(info)};
            if (GetGUIThreadInfo(GetCurrentThreadId(),&info) && info.hwndCaret &&
                info.rcCaret.bottom>info.rcCaret.top) {
                caret=info.rcCaret;
                MapWindowPoints(info.hwndCaret,nullptr,reinterpret_cast<POINT*>(&caret),2);
            } else if (info.hwndFocus) {
                ComPtr<IAccessible> acc;
                if (SUCCEEDED(AccessibleObjectFromWindow(info.hwndFocus,OBJID_CARET,IID_PPV_ARGS(&acc)))) {
                    VARIANT self{}; self.vt=VT_I4; self.lVal=CHILDID_SELF;
                    LONG x=0,y=0,w=0,h=0;
                    if (SUCCEEDED(acc->accLocation(&x,&y,&w,&h,self)) && h>0) caret={x,y,x+w,y+h};
                }
            }
            return S_OK;
        }
        if (replaceRange) {
            LONG cmp=0; BOOL empty=FALSE;
            wchar_t content[32]{}; ULONG n=0;
            if (FAILED(range->IsEmpty(cookie,&empty)) || !empty ||
                FAILED(range->CompareEnd(cookie,replaceRange.Get(),TF_ANCHOR_END,&cmp)) || cmp!=0 ||
                FAILED(replaceRange->GetText(cookie,0,content,32,&n)) ||
                std::wstring(content,n)!=replaceText) return S_FALSE;
            TF_SELECTION previous{replaceRange.Get(),{TF_AE_NONE,FALSE}};
            if (FAILED(context->SetSelection(cookie,1,&previous))) return E_FAIL;
        }
        ComPtr<ITfRange> target;
        ComPtr<ITfComposition> composition;
        HRESULT hr = S_OK;
        if (preedit && preedit->live) {
            composition = preedit->live;
            hr = composition->GetRange(&target);
        } else {
            ComPtr<ITfInsertAtSelection> insert;
            hr = context.As(&insert);
            if (SUCCEEDED(hr)) hr = insert->InsertTextAtSelection(cookie,TF_IAS_QUERYONLY,nullptr,0,&target);
            ComPtr<ITfContextComposition> owner;
            if (SUCCEEDED(hr)) hr = context.As(&owner);
            ITfCompositionSink *sink = preedit ? static_cast<ITfCompositionSink*>(preedit.Get()) : this;
            if (SUCCEEDED(hr)) hr = owner->StartComposition(cookie,target.Get(),sink,&composition);
            if (SUCCEEDED(hr) && updating) preedit->live = composition;
        }
        if (FAILED(hr) || !composition) return FAILED(hr) ? hr : E_FAIL;
        hr = target->SetText(cookie, 0, text.data(), LONG(text.size()));
        if (SUCCEEDED(hr)) {
            target->Clone(&writtenRange);
            target->Collapse(cookie, TF_ANCHOR_END);
            TF_SELECTION after{target.Get(), {TF_AE_NONE, FALSE}};
            hr = context->SetSelection(cookie, 1, &after);
        }
        if (updating && SUCCEEDED(hr)) {
            ComPtr<ITfContextView> view;
            BOOL clipped = FALSE;
            RECT pos{};
            if (SUCCEEDED(context->GetActiveView(&view)) &&
                SUCCEEDED(view->GetTextExt(cookie,target.Get(),&pos,&clipped)) && pos.bottom>pos.top)
                caret=pos;
            return S_OK;
        }
        if (preedit) preedit->live.Reset();
        HRESULT end = composition->EndComposition(cookie);
        if (SUCCEEDED(hr) && SUCCEEDED(end)) {
            auto characters=[](const std::wstring &value) {
                return std::count_if(value.begin(),value.end(),[](wchar_t c){ return c<0xdc00 || c>0xdfff; });
            };
            auto delta=characters(text)-characters(replaceText);
            lookup(":count/"+std::to_string(delta));
        }
        if (SUCCEEDED(hr) && SUCCEEDED(end) && committed) {
            ComPtr<ITfContextView> view;
            BOOL clipped = FALSE;
            RECT pos = caret;
            RECT measured{};
            if (SUCCEEDED(context->GetActiveView(&view)) &&
                SUCCEEDED(view->GetTextExt(cookie,target.Get(),&measured,&clipped)) &&
                measured.bottom>measured.top) pos=measured;
            committed(pos);
        }
        return FAILED(hr) ? hr : end;
    }
private:
    ComPtr<ITfReadOnlyProperty> appProperty_;
};

class Tip final : public RuntimeClass<Classic, ITfTextInputProcessor, ITfKeyEventSink,
                                      ITfThreadMgrEventSink> {
    ComPtr<ITfThreadMgr> manager;
    ComPtr<ITfContext> composing;
    TfClientId client{};
    DWORD focusCookie = TF_INVALID_COOKIE;
    std::string code;
    std::vector<std::wstring> words;
    size_t offset = 0;
    CandidateBubble bubble;
    ComPtr<Preedit> preedit;
    bool predicting = false;
    bool rightShiftTap = false, englishWord = false;
    static bool shiftKey(WPARAM key) { return key==VK_SHIFT || key==VK_LSHIFT || key==VK_RSHIFT; }
    static bool rightShift(WPARAM key, LPARAM lp) {
        if (key==VK_RSHIFT) return true;
        return key==VK_SHIFT && (((lp>>16)&255)==0x36 ||
            (((lp>>16)&255)==0 && (GetKeyState(VK_RSHIFT)&0x8000)));
    }
    bool soloRightShift(WPARAM key, LPARAM lp) {
        return rightShift(key,lp) &&
            !((GetKeyState(VK_LSHIFT)|GetKeyState(VK_CONTROL)|GetKeyState(VK_MENU)|
               GetKeyState(VK_LWIN)|GetKeyState(VK_RWIN))&0x8000);
    }
    void endEnglish() {
        rightShiftTap=false;
        if (englishWord) lookup(":english-off");
        englishWord=false;
    }
    void shiftReleased(WPARAM key, LPARAM lp) {
        if (rightShiftTap && shiftKey(key) && key!=VK_LSHIFT && ((lp>>16)&255)!=0x2a) {
            clear();
            englishWord=lookup(":english-toggle")==L"+";
        }
        rightShiftTap=false;
    }
    void turn(bool next) {
        if (next && offset+9<words.size()) offset+=9;
        if (!next && offset>=9) offset-=9;
        bubble.show(lastCaret,words,offset);
    }
    RECT lastCaret{};
    unsigned generation = 0;
    static bool widthShortcut(WPARAM key) {
        return key == VK_TAB && !(GetKeyState(VK_CONTROL)&0x8000) &&
            !((GetKeyState(VK_SHIFT)|GetKeyState(VK_MENU)|GetKeyState(VK_LWIN)|GetKeyState(VK_RWIN))&0x8000);
    }
    unsigned panelSerial=0;
    std::string route;
    ComPtr<ITfRange> symbolRange;
    std::wstring symbolText;
    std::wstring publish(const std::string &request) {
        HWND hwnd=bubble.ensureWindow();
        if (!hwnd) return lookup(request);
        route="@"+std::to_string(reinterpret_cast<UINT_PTR>(hwnd))+"."+std::to_string(++panelSerial)+" ";
        return lookup(route+request);
    }
    void unpublish() {
        if (!route.empty()) {
            auto previous=std::move(route); route.clear();
            lookup(previous+":off");
        }
    }
    void clear() {
        unpublish(); symbolRange.Reset(); symbolText.clear();
        ComPtr<Preedit> old;
        old.Swap(preedit);
        if (old && old->live && composing) {
            HRESULT result;
            composing->RequestEditSession(client,old.Get(),TF_ES_READWRITE|TF_ES_ASYNCDONTCARE,&result);
        }
        ++generation; predicting=false; code.clear(); words.clear(); offset = 0; composing.Reset();
        bubble.hide();
    }
    static char punctuationKey(WPARAM key) {
        BYTE state[256]{};
        if (!GetKeyboardState(state)) return 0;
        wchar_t output[4]{};
        HKL layout=GetKeyboardLayout(0);
        int count=ToUnicodeEx(UINT(key), MapVirtualKeyExW(UINT(key),MAPVK_VK_TO_VSC,layout),
                              state,output,4,4,layout);
        return count==1 && output[0]<128 && std::ispunct(int(output[0])) ? char(output[0]) : 0;
    }
    void setWords(const std::wstring &reply) {
        words.clear(); offset=0;
        for (size_t start=1; start<reply.size();) {
            auto end=reply.find(L'\t',start);
            words.push_back(reply.substr(start,end-start));
            if (end==std::wstring::npos) break;
            start=end+1;
        }
    }
    void predictAfter(Edit *edit) {
        if (edit->text.empty()) return;
        ComPtr<Tip> self(this);
        ComPtr<ITfContext> ctx=edit->context;
        unsigned current=generation;
        wchar_t last=edit->text.back();
        edit->committed=[self,ctx,current,last](RECT caret) {
            if (self->generation!=current || self->composing!=ctx) return;
            self->clear();
            if (last<L'一' || last>L'鿿') return;
            char bytes[4];
            int n=WideCharToMultiByte(CP_UTF8,0,&last,1,bytes,sizeof(bytes),nullptr,nullptr);
            auto reply=self->publish(":next/"+std::string(bytes,n));
            if (reply.size()<2 || reply.front()!=L'+') return;
            self->setWords(reply);
            self->predicting=true; self->composing=ctx; self->lastCaret=caret;
            self->bubble.show(caret,self->words,0);
        };
    }
    void commitChoice(const std::wstring &word) {
        if (!composing || word.empty()) return;
        ComPtr<ITfDocumentMgr> doc;
        ComPtr<ITfContext> top;
        if (FAILED(manager->GetFocus(&doc)) || !doc || FAILED(doc->GetTop(&top)) || top!=composing) {
            clear(); return;
        }
        auto edit=Make<Edit>(); edit->context=composing; edit->preedit=preedit; edit->text=word;
        edit->replaceRange=symbolRange; edit->replaceText=symbolText;
        edit->caret=lastCaret; predictAfter(edit.Get());
        HRESULT result=E_FAIL;
        HRESULT hr=composing->RequestEditSession(client,edit.Get(),TF_ES_READWRITE|TF_ES_ASYNCDONTCARE,&result);
        if (FAILED(hr) || FAILED(result)) clear();
    }
    bool handles(ITfContext *ctx, WPARAM key) {
        if (composing && (composing.Get()!=ctx || (preedit && !preedit->live))) clear();
        if (!ctx || assistantProcess) return false;
        if (key==VK_SHIFT || key==VK_LSHIFT || key==VK_RSHIFT) return false;
        if (englishWord && !(key>='A' && key<='Z')) {
            if (key!=VK_BACK) endEnglish();
            return false;
        }
        if (widthShortcut(key)) return true;
        for (int mod : {VK_CONTROL,VK_MENU,VK_LWIN,VK_RWIN}) {
            if (GetKeyState(mod)&0x8000) { clear(); return false; }
        }
        TF_STATUS status{};
        if (FAILED(ctx->GetStatus(&status)) || (status.dwStaticFlags & TF_SD_READONLY)) {
            clear(); return false;
        }
        if (punctuationKey(key)) return true;
        if (key >= 'A' && key <= 'Z') return true;
        if (GetKeyState(VK_SHIFT)&0x8000) { clear(); return false; }
        if (predicting) {
            if (key==VK_SPACE || key==VK_RETURN || key==VK_ESCAPE || key==VK_NEXT || key==VK_PRIOR || (key>='1' && key<='9')) return true;
            clear(); return false;
        }
        if (code.empty()) return false;
        if (key==VK_BACK || key==VK_ESCAPE || key==VK_SPACE || key==VK_RETURN ||
            key==VK_NEXT || key==VK_PRIOR || (key>='1' && key<='9')) return true;
        clear(); return false;
    }
public:
    STDMETHODIMP Activate(ITfThreadMgr *mgr, TfClientId id) override {
        manager = mgr; client = id;
        bubble.turn = [this](bool next){ turn(next); };
        bubble.choose = [this](size_t slot) {
            if (offset+slot<words.size()) commitChoice(words[offset+slot]);
        };
        bubble.panelChoice = [this](unsigned serial) {
            if (!composing || route.empty() || serial!=panelSerial) return;
            auto answer=lookup(route+":take");
            if (answer.size()>1 && answer.front()==L'+') commitChoice(answer.substr(1));
        };
        ComPtr<ITfKeystrokeMgr> keys;
        ComPtr<ITfSource> source;
        HRESULT hr = manager.As(&keys);
        if (SUCCEEDED(hr)) hr = keys->AdviseKeyEventSink(id, this, TRUE);
        if (SUCCEEDED(hr) && SUCCEEDED(manager.As(&source)))
            source->AdviseSink(IID_ITfThreadMgrEventSink, static_cast<ITfThreadMgrEventSink*>(this), &focusCookie);
        return hr;
    }
    STDMETHODIMP Deactivate() override {
        endEnglish(); clear();
        ComPtr<ITfKeystrokeMgr> keys;
        ComPtr<ITfSource> source;
        if (manager && SUCCEEDED(manager.As(&keys))) keys->UnadviseKeyEventSink(client);
        if (focusCookie != TF_INVALID_COOKIE && SUCCEEDED(manager.As(&source))) source->UnadviseSink(focusCookie);
        focusCookie = TF_INVALID_COOKIE;
        manager.Reset(); return S_OK;
    }
    STDMETHODIMP OnSetFocus(BOOL active) override { if (!active) { endEnglish(); clear(); } return S_OK; }
    STDMETHODIMP OnSetFocus(ITfDocumentMgr*, ITfDocumentMgr*) override { endEnglish(); clear(); return S_OK; }
    STDMETHODIMP OnInitDocumentMgr(ITfDocumentMgr*) override { return S_OK; }
    STDMETHODIMP OnUninitDocumentMgr(ITfDocumentMgr*) override { return S_OK; }
    STDMETHODIMP OnPushContext(ITfContext*) override { clear(); return S_OK; }
    STDMETHODIMP OnPopContext(ITfContext*) override { clear(); return S_OK; }
    STDMETHODIMP OnTestKeyDown(ITfContext *ctx, WPARAM key, LPARAM lp, BOOL *eat) override {
        *eat=FALSE;
        if (!ctx || assistantProcess) return S_OK;
        if (shiftKey(key)) {
            if (!rightShift(key,lp)) rightShiftTap=false;
            *eat=soloRightShift(key,lp);
            return S_OK;
        }
        rightShiftTap=false;
        *eat=handles(ctx,key); return S_OK;
    }
    STDMETHODIMP OnKeyDown(ITfContext *ctx, WPARAM key, LPARAM lp, BOOL *eat) override {
        *eat=FALSE;
        if (!ctx || assistantProcess) return S_OK;
        if (shiftKey(key)) {
            if (!(lp & (1UL<<30))) rightShiftTap=soloRightShift(key,lp);
            *eat=rightShiftTap;
            return S_OK;
        }
        rightShiftTap=false;
        if (!handles(ctx,key)) return S_OK;
        if ((key==VK_SPACE || key==VK_RETURN || (key>='1' && key<='9')) && !words.empty()) {
            size_t slot=(key>='1' && key<='9') ? size_t(key-'1') : 0;
            if (offset+slot<words.size()) commitChoice(words[offset+slot]);
            *eat=TRUE; return S_OK;
        }
        if (key == VK_ESCAPE) { clear(); *eat=TRUE; return S_OK; }
        auto edit = Make<Edit>(); edit->context = ctx;
        HRESULT result = E_FAIL;
        HRESULT hr = ctx->RequestEditSession(client, edit.Get(), TF_ES_SYNC|TF_ES_READ, &result);
        if (FAILED(hr) || result!=S_OK || !edit->eligible) { clear(); return S_OK; }
        edit->preedit=preedit;
        if (widthShortcut(key)) {
            *eat=(lp & (1UL<<30)) || lookup(":width")==L"+";
            return S_OK;
        }
        if (key>='A' && key<='Z' && (code.empty() ||
                (GetKeyState(VK_LSHIFT)&GetKeyState(VK_RSHIFT)&0x8000))) {
            bool both=GetKeyState(VK_LSHIFT)&GetKeyState(VK_RSHIFT)&0x8000;
            englishWord=lookup(both ? ":english-on" : ":english?")==L"+";
            if (englishWord) {
                clear();
                bool upper=bool(GetKeyState(VK_SHIFT)&0x8000)!=bool(GetKeyState(VK_CAPITAL)&1);
                edit->preedit.Reset();
                edit->text.assign(1, upper ? wchar_t(key) : wchar_t(key-'A'+'a'));
                hr=ctx->RequestEditSession(client,edit.Get(),TF_ES_SYNC|TF_ES_READWRITE,&result);
                *eat=SUCCEEDED(hr) && result==S_OK;
                return S_OK;
            }
        }
        if (!words.empty() && (key==VK_OEM_PLUS || key==VK_OEM_MINUS || key==VK_NEXT || key==VK_PRIOR)) {
            turn(key==VK_OEM_PLUS || key==VK_NEXT); *eat=TRUE; return S_OK;
        }
        if (symbolRange) clear();
        if (predicting && (punctuationKey(key) || (key>='A' && key<='Z'))) clear();
        if (char symbol=punctuationKey(key)) {
            auto reply=lookup(std::string(":")+symbol);
            if (reply.size()<2 || reply.front()!=L'+') return S_OK;
            edit->text=reply.substr(1);
            if (!code.empty()) {
                std::wstring prefix=words.empty()?std::wstring(code.begin(),code.end()):words[offset];
                edit->text=prefix+edit->text;
            }
            hr=ctx->RequestEditSession(client,edit.Get(),TF_ES_SYNC|TF_ES_READWRITE,&result);
            *eat=SUCCEEDED(hr) && result==S_OK;
            if (*eat) {
                clear();
                if (edit->writtenRange) {
                    composing=ctx; symbolRange=edit->writtenRange; symbolText=edit->text;
                    // When a symbol commits a pending word, constrain corrections to the symbol.
                    if (symbolText==reply.substr(1)) publish(std::string(":symbol/")+symbol);
                }
            }
            return S_OK;
        }
        if (key==VK_SPACE || key==VK_RETURN || (key>='1' && key<='9')) {
            size_t index = offset + (key>='1' && key<='9' ? key-'1' : 0);
            if (index<words.size()) edit->text=words[index];
            else if (!code.empty() && (key==VK_RETURN || key==VK_SPACE)) edit->text.assign(code.begin(),code.end());
            else { *eat=TRUE; return S_OK; }
            predictAfter(edit.Get());
            hr = ctx->RequestEditSession(client,edit.Get(),TF_ES_SYNC|TF_ES_READWRITE,&result);
            *eat = SUCCEEDED(hr) && result==S_OK;
            if (!*eat) clear();
            return S_OK;
        }
        if (key==VK_NEXT || key==VK_PRIOR) {
            if (key==VK_NEXT && offset+9<words.size()) offset+=9;
            if (key==VK_PRIOR && offset>=9) offset-=9;
        } else {
            if (code.empty()) bubble.palette(lookup(":palette"));
            if (key==VK_BACK) code.pop_back();
            else {
                bool upper = bool(GetKeyState(VK_SHIFT)&0x8000) != bool(GetKeyState(VK_CAPITAL)&1);
                code.push_back(upper ? char(key) : char('a'+key-'A'));
            }
            if (code.empty()) { clear(); *eat=TRUE; return S_OK; }
            if (code.size()<=64) {
                std::string folded=code;
                for (char &letter : folded) letter=char(std::tolower(letter));
                auto reply=folded==code ? publish(folded) : lookup(folded);
                if (folded!=code) unpublish();
                if (reply.empty() || reply[0]!=L'+') { clear(); return S_OK; }
                setWords(folded==code ? reply : L"+");
            } else {
                unpublish(); words.clear();
                offset=0;
            }
            if (!preedit) preedit=Make<Preedit>();
            composing=ctx;
            edit->preedit=preedit;
            edit->updating=true;
            edit->text.assign(code.begin(),code.end());
            hr=ctx->RequestEditSession(client,edit.Get(),TF_ES_SYNC|TF_ES_READWRITE,&result);
            if (FAILED(hr) || result!=S_OK) { clear(); return S_OK; }
        }
        lastCaret=edit->caret; composing = ctx; bubble.show(edit->caret,words,offset); *eat=TRUE; return S_OK;
    }
    STDMETHODIMP OnTestKeyUp(ITfContext*, WPARAM key, LPARAM, BOOL *eat) override {
        *eat=rightShiftTap && shiftKey(key); return S_OK;
    }
    STDMETHODIMP OnKeyUp(ITfContext*, WPARAM key, LPARAM lp, BOOL *eat) override {
        *eat=rightShiftTap && shiftKey(key);
        if (*eat) shiftReleased(key,lp);
        return S_OK;
    }
    STDMETHODIMP OnPreservedKey(ITfContext*, REFGUID, BOOL *eat) override { *eat=FALSE; return S_OK; }
};

class Factory final : public RuntimeClass<Classic,IClassFactory> {
public:
    STDMETHODIMP CreateInstance(IUnknown *outer, REFIID iid, void **out) override {
        if (outer) return CLASS_E_NOAGGREGATION;
        auto tip=Make<Tip>();
        return tip ? tip.CopyTo(iid,out) : E_OUTOFMEMORY;
    }
    STDMETHODIMP LockServer(BOOL lock) override {
        auto &m=Module<InProc>::GetModule(); if (lock) m.IncrementObjectCount(); else m.DecrementObjectCount();
        return S_OK;
    }
};
extern "C" HRESULT WINAPI DllGetClassObject(REFCLSID id, REFIID iid, void **out) {
    if (id!=serviceId) return CLASS_E_CLASSNOTAVAILABLE;
    Module<InProc>::GetModule();
    auto factory=Make<Factory>(); return factory ? factory.CopyTo(iid,out) : E_OUTOFMEMORY;
}
extern "C" HRESULT WINAPI DllCanUnloadNow() {
    return Module<InProc>::GetModule().GetObjectCount()==0 ? S_OK : S_FALSE;
}
extern "C" HRESULT WINAPI RegisterTip() {
    wchar_t file[MAX_PATH], guid[40];
    if (!GetModuleFileNameW(module,file,MAX_PATH)) return E_FAIL;
    StringFromGUID2(serviceId,guid,40);
    std::wstring sub=L"Software\\Classes\\CLSID\\"; sub+=guid; sub+=L"\\InprocServer32";
    LSTATUS err=RegSetKeyValueW(HKEY_CURRENT_USER,sub.c_str(),nullptr,REG_SZ,file,
                                 DWORD((wcslen(file)+1)*sizeof(wchar_t)));
    if (err==ERROR_SUCCESS) err=RegSetKeyValueW(HKEY_CURRENT_USER,sub.c_str(),L"ThreadingModel",
                                                REG_SZ,L"Apartment",sizeof(L"Apartment"));
    if (err) return HRESULT_FROM_WIN32(err);
    ComPtr<ITfCategoryMgr> cat;
    HRESULT hr=CoCreateInstance(CLSID_TF_CategoryMgr,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&cat));
    if (SUCCEEDED(hr)) hr=cat->RegisterCategory(serviceId,GUID_TFCAT_TIP_KEYBOARD,serviceId);
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    if (SUCCEEDED(hr)) hr=profiles(&mgr);
    if (FAILED(hr)) return hr;
    const wchar_t name[]=L"急速输入法";
    return mgr->RegisterProfile(serviceId,language,profileId,name,ARRAYSIZE(name)-1,file,
                        ULONG(wcslen(file)),0,nullptr,0x00000409,FALSE,0);
}
BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {
    if (reason==DLL_PROCESS_ATTACH) module=instance;
    return TRUE;
}

extern "C" HRESULT WINAPI DllRegisterServer() {
    HRESULT init=CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
    HRESULT hr=RegisterTip();
    if (SUCCEEDED(init)) CoUninitialize();
    return hr;
}
extern "C" HRESULT WINAPI DllUnregisterServer() {
    HRESULT init=CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
    ComPtr<ITfInputProcessorProfileMgr> mgr;
    HRESULT hr=profiles(&mgr);
    if (SUCCEEDED(hr)) hr=mgr->UnregisterProfile(serviceId,language,profileId,0);
    mgr.Reset();
    ComPtr<ITfCategoryMgr> cat;
    if (SUCCEEDED(CoCreateInstance(CLSID_TF_CategoryMgr,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&cat))))
        cat->UnregisterCategory(serviceId,GUID_TFCAT_TIP_KEYBOARD,serviceId);
    cat.Reset();
    wchar_t guid[40]; StringFromGUID2(serviceId,guid,40);
    std::wstring path=L"Software\\Classes\\CLSID\\"; path+=guid;
    RegDeleteTreeW(HKEY_CURRENT_USER,path.c_str());
    if (SUCCEEDED(init)) CoUninitialize();
    return hr;
}
