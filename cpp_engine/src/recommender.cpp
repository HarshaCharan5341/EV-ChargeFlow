#include <algorithm>
#include <chrono>

#include "engine.h"

J recommend(const J& in) {
    using C = std::chrono::steady_clock;
    auto tm = C::now();
    auto items = in.at("items").asA();
    auto w = in.at("weights");
    if (items.size() > 10000)
        throw std::runtime_error("recommendation input too large");
    double md = 0, mw = 0, mc = 0, mt = 0;
    for (auto& i : items)
        if (i.at("compatible").boolean(false)) {
            md = std::max(md, i.at("distance").num());
            if (i.at("wait_known").boolean(true))
                mw = std::max(mw, i.at("wait").num());
            if (i.at("price_known").boolean(true))
                mc = std::max(mc, i.at("price").num());
            if (i.at("duration_known").boolean(true))
                mt = std::max(mt, i.at("duration").num());
        }
    J::A out;
    for (size_t ix = 0; ix < items.size(); ++ix) {
        auto& i = items[ix];
        bool ok = i.at("compatible").boolean(false);
        bool kw = i.at("wait_known").boolean(true), kc = i.at("price_known").boolean(true),
             kt = i.at("duration_known").boolean(true);
        double wd = w.at("distance").num(.4), ww = w.at("wait").num(0), wc = w.at("cost").num(.3),
               wt = w.at("duration").num(.2), wcompat = w.at("compatibility").num(.1);
        double d = md ? i.at("distance").num() / md : 0,
               wait = mw && kw ? i.at("wait").num() / mw : 0,
               c = mc && kc ? i.at("price").num() / mc : 0,
               t = mt && kt ? i.at("duration").num() / mt : 0;
        double denom = wd + (kw ? ww : 0) + (kc ? wc : 0) + (kt ? wt : 0) + wcompat;
        double score = ok && denom > 0
                           ? 100 *
                                 (wd * (1 - d) + (kw ? ww * (1 - wait) : 0) +
                                  (kc ? wc * (1 - c) : 0) + (kt ? wt * (1 - t) : 0) + wcompat) /
                                 denom
                           : 0;
        J priceComponent = kc ? J(1 - c) : J(), durationComponent = kt ? J(1 - t) : J(),
          waitComponent = kw ? J(1 - wait) : J();
        out.emplace_back(J::O{{"index", (int)ix},
                              {"score", score},
                              {"compatible", ok},
                              {"components",
                               J::O{{"distance", 1 - d},
                                    {"wait", waitComponent},
                                    {"cost", priceComponent},
                                    {"duration", durationComponent},
                                    {"compatibility", ok ? 1 : 0}}}});
    }
    std::stable_sort(out.begin(), out.end(), [](auto& a, auto& b) {
        return a.at("score").num() > b.at("score").num();
    });
    return J::O{{"success", true},
                {"items", out},
                {"elapsed_ms", std::chrono::duration<double, std::milli>(C::now() - tm).count()}};
}
