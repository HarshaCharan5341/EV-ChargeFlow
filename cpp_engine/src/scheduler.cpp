#include <algorithm>
#include <chrono>

#include "engine.h"
J schedule(const J& in) {
    using C = std::chrono::steady_clock;
    auto t = C::now();
    auto req = in.at("requests").asA();
    auto ports = in.at("ports").asA();
    if (req.size() > 500 || ports.size() > 2000)
        throw std::runtime_error("schedule input too large");
    std::stable_sort(req.begin(), req.end(), [](const J& a, const J& b) {
        double da = a.at("deadline").num(1e18), db = b.at("deadline").num(1e18);
        if (da != db)
            return da < db;
        return a.at("start").num() < b.at("start").num();
    });
    struct Slot {
        int id;
        double power;
        std::vector<std::pair<double, double>> busy;
    };
    std::vector<Slot> ss;
    for (auto& p : ports)
        ss.push_back({(int)p.at("id").num(-1), p.at("power").num(0), {}});
    J::A allocations;
    int success = 0;
    double totalWait = 0;
    for (auto& r : req) {
        int rid = (int)r.at("id").num(-1);
        double start = r.at("start").num(0), deadline = r.at("deadline").num(1e18),
               dur = r.at("duration").num(0), power = r.at("power").num(0);
        if (dur <= 0 || power <= 0)
            throw std::runtime_error("invalid request interval");
        bool found = false;
        double best = 1e100;
        int bi = -1;
        for (auto& s : ss)
            if (s.power >= power) {
                double at = start;
                std::sort(s.busy.begin(), s.busy.end());
                for (auto interval : s.busy) {
                    double a = interval.first, b = interval.second;
                    if (at + dur <= a)
                        break;
                    if (at < b)
                        at = b;
                }
                if (at + dur <= deadline && at < best) {
                    best = at;
                    bi = s.id;
                    found = true;
                }
            }
        if (found) {
            for (auto& s : ss)
                if (s.id == bi)
                    s.busy.push_back(std::make_pair(best, best + dur));
            ++success;
            totalWait += best - start;
            allocations.emplace_back(J::O{{"request", rid},
                                          {"port", bi},
                                          {"start", best},
                                          {"end", best + dur},
                                          {"wait", best - start}});
        } else
            allocations.emplace_back(J::O{{"request", rid}, {"allocated", false}});
    }
    double ms = std::chrono::duration<double, std::milli>(C::now() - t).count();
    return J::O{{"success", true},
                {"allocations", allocations},
                {"allocated", success},
                {"average_wait", success ? totalWait / success : 0},
                {"elapsed_ms", ms},
                {"strategy", "earliest-feasible interval with earliest-deadline priority"}};
}
