#pragma once
#include <cwctype>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

// ONNX exporters use JSON lists/objects or Python literal dictionaries. Parse
// the class table without executing metadata or guessing across a broken value.
inline std::vector<std::wstring> modelClassNames(std::wstring_view text) {
    if (text.empty() || text.size() > 1024U * 1024U) return {};
    size_t pos = 0;
    const auto skip = [&] { while (pos < text.size() && std::iswspace(text[pos])) ++pos; };
    const auto next = [&] { return pos < text.size() ? text[pos] : L'\0'; };
    const auto quoted = [&](std::wstring& out) {
        const wchar_t quote = next();
        if (quote != L'\'' && quote != L'"') return false;
        ++pos;
        while (pos < text.size()) {
            wchar_t c = text[pos++];
            if (c == quote) return true;
            if (c == L'\\') {
                if (pos == text.size()) return false;
                c = text[pos++];
                if (c == L'u') {
                    unsigned value = 0;
                    for (int i=0;i<4;++i) {
                        const auto h = std::towlower(next());
                        if (h >= L'0' && h <= L'9') value = value * 16 + h - L'0';
                        else if (h >= L'a' && h <= L'f') value = value * 16 + 10 + h - L'a';
                        else return false;
                        ++pos;
                    }
                    c = static_cast<wchar_t>(value);
                } else if (c != L'\'' && c != L'"' && c != L'\\' && c != L'/') return false;
            }
            if (c < L' ') return false;
            out.push_back(c);
        }
        return false;
    };
    skip();
    const wchar_t opening=next();
    if (opening != L'[' && opening != L'{') return {};
    const wchar_t closing=opening==L'{'?L'}':L']';
    ++pos; skip();
    std::vector<std::wstring> names;
    while (next()!=closing) {
        size_t id=names.size();
        if (opening==L'{') {
            wchar_t quote=next();
            if (quote==L'\'' || quote==L'"') ++pos;
            else quote=0;
            id=0;
            if (next()<L'0' || next()>L'9') return {};
            while (next()>=L'0' && next()<=L'9') {
                id=id*10+(text[pos++]-L'0');
                if (id>=4096) return {};
            }
            if (quote) {
                if (next()!=quote) return {};
                ++pos;
            }
            skip();
            if (next()!=L':') return {};
            ++pos; skip();
        }
        std::wstring value;
        if (id>=4096 || !quoted(value)) return {};
        if (id>=names.size()) names.resize(id+1);
        names[id]=std::move(value);
        skip();
        if (next()==closing) break;
        if (next()!=L',') return {};
        ++pos; skip();
    }
    ++pos; skip();
    if (pos != text.size()) return {};
    return names;
}
