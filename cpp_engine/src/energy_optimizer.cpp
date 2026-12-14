#include <algorithm>
#include <chrono>
#include <cmath>

#include "engine.h"
J energy(const J& in) {
    using C = std::chrono::steady_clock;
    auto tm = C::now();
    auto vehicles = in.at("vehicles").asA();
    auto slots = in.at("slots").asA();
    if (vehicles.size() > 1000 || slots.size() > 10000)
        throw std::runtime_error("energy schedule input too large");
    struct S {
        int id;
        double cap, price;
    };
    std::vector<S> priced, early;
    for (auto& v : slots) {
        double cap = v.at("capacity").num(), price = v.at("price").num();
        if (!std::isfinite(cap) || !std::isfinite(price) || cap < 0 || price < 0)
            throw std::runtime_error("invalid energy slot");
        S slot = {(int)v.at("id").num(), cap, price};
        priced.push_back(slot);
        early.push_back(slot);
    }
    std::sort(
        priced.begin(), priced.end(), [](const S& a, const S& b) { return a.price < b.price; });
    std::sort(early.begin(), early.end(), [](const S& a, const S& b) { return a.id < b.id; });
    // Deadlines define nested eligible slot sets: allocate earlier deadlines
    // first so a flexible late request cannot consume capacity needed by one
    // that has fewer available slots.
    std::stable_sort(vehicles.begin(), vehicles.end(), [](const J& a, const J& b) {
        double da = a.at("deadline_slot").num(1e18), db = b.at("deadline_slot").num(1e18);
        if (da != db)
            return da < db;
        return a.at("id").num() < b.at("id").num();
    });
    double baselineCost = 0;
    int baselineComplete = 0;
    for (auto& v : vehicles) {
        double left = v.at("energy").num(), power = v.at("max_power").num(),
               deadline = v.at("deadline_slot").num(1e18);
        if (!std::isfinite(left) || !std::isfinite(power) || !std::isfinite(deadline) || left < 0 ||
            power <= 0)
            throw std::runtime_error("invalid energy request");
        for (auto& slot : early) {
            if (slot.id > deadline || slot.cap <= 0)
                continue;
            double q = std::min(left, std::min(power, slot.cap));
            left -= q;
            slot.cap -= q;
            baselineCost += q * slot.price;
            if (left < 1e-9)
                break;
        }
        if (left < 1e-9)
            ++baselineComplete;
    }
    J::A plans;
    int complete = 0;
    double total = 0;
    for (auto& v : vehicles) {
        double need = v.at("energy").num(), deadline = v.at("deadline_slot").num(1e18),
               power = v.at("max_power").num();
        J::A alloc;
        double left = need, cost = 0;
        for (auto& slot : priced) {
            if (slot.id > deadline || slot.cap <= 0)
                continue;
            double qty = std::min(left, std::min(power, slot.cap));
            if (qty > 0) {
                alloc.emplace_back(J::O{{"slot", slot.id}, {"energy", qty}, {"price", slot.price}});
                left -= qty;
                cost += qty * slot.price;
                slot.cap -= qty;
            }
            if (left < 1e-9)
                break;
        }
        bool ok = left < 1e-9;
        if (ok)
            ++complete;
        total += cost;
        plans.emplace_back(J::O{{"vehicle", v.at("id")},
                                {"feasible", ok},
                                {"unserved_kwh", std::max(0., left)},
                                {"cost", cost},
                                {"allocations", alloc}});
    }
    return J::O{{"success", true},
                {"plans", plans},
                {"completed", complete},
                {"total", (int)vehicles.size()},
                {"total_cost", total},
                {"optimized_cost", total},
                {"baseline_cost", baselineCost},
                {"baseline_completed", baselineComplete},
                {"elapsed_ms", std::chrono::duration<double, std::milli>(C::now() - tm).count()}};
}
