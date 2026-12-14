#include <cmath>
#include <iostream>
#include <stdexcept>

#include "engine.h"

static void require(bool condition, const char* message) {
    if (!condition)
        throw std::runtime_error(message);
}

int main() {
    try {
        J graph = J::O{{"source", 0},
                       {"destination", 3},
                       {"nodes",
                        J::A{J::O{{"id", 0}, {"x", 0}, {"y", 0}},
                             J::O{{"id", 1}, {"x", 1}, {"y", 0}},
                             J::O{{"id", 2}, {"x", 0}, {"y", 1}},
                             J::O{{"id", 3}, {"x", 3}, {"y", 0}}}},
                       {"edges",
                        J::A{J::O{{"from", 0}, {"to", 1}, {"weight", 1}},
                             J::O{{"from", 1}, {"to", 3}, {"weight", 2}},
                             J::O{{"from", 0}, {"to", 2}, {"weight", 1}},
                             J::O{{"from", 2}, {"to", 3}, {"weight", 4}}}}};
        auto d = shortest(graph, false);
        auto a = shortest(graph, true);
        require(d.at("success").boolean() && d.at("distance").num() == 3, "Dijkstra shortest path");
        require(a.at("success").boolean() && a.at("distance").num() == 3, "A-star shortest path");
        require(d.at("path").asA().size() == 3 && d.at("path").asA()[1].num() == 1,
                "Dijkstra path reconstruction");

        J requests = J::O{
            {"ports", J::A{J::O{{"id", 4}, {"power", 50}}}},
            {"requests",
             J::A{
                 J::O{{"id", 1}, {"start", 0}, {"deadline", 3}, {"duration", 2}, {"power", 40}},
                 J::O{{"id", 2}, {"start", 1}, {"deadline", 4}, {"duration", 2}, {"power", 40}},
                 J::O{{"id", 3}, {"start", 0}, {"deadline", 2}, {"duration", 1}, {"power", 100}}}}};
        auto scheduled = schedule(requests);
        require(scheduled.at("allocated").num() == 2, "port scheduling count");
        require(scheduled.at("allocations").asA()[2].at("start").num() == 2,
                "port scheduling non-overlap");

        J flowin =
            J::O{{"stations",
                  J::A{J::O{{"id", 10}, {"capacity", 1}}, J::O{{"id", 20}, {"capacity", 1}}}},
                 {"demands",
                  J::A{J::O{{"id", 1},
                            {"energy", 1},
                            {"costs", J::A{1, 2}},
                            {"compatible", J::A{true, true}}},
                       J::O{{"id", 2},
                            {"energy", 1},
                            {"costs", J::A{1, 100}},
                            {"compatible", J::A{true, true}}}}}};
        auto assigned = flow(flowin);
        require(assigned.at("feasible").boolean() && assigned.at("allocated").num() == 2,
                "min-cost flow completeness");
        require(std::abs(assigned.at("total_cost").num() - 3) < 1e-9,
                "min-cost flow residual reassignment");

        J energyin =
            J::O{{"slots",
                  J::A{J::O{{"id", 0}, {"capacity", 5}, {"price", 10}},
                       J::O{{"id", 1}, {"capacity", 5}, {"price", 1}},
                       J::O{{"id", 2}, {"capacity", 5}, {"price", 0}}}},
                 {"vehicles",
                  J::A{J::O{{"id", 7}, {"energy", 5}, {"deadline_slot", 1}, {"max_power", 5}}}}};
        auto energyResult = energy(energyin);
        require(energyResult.at("completed").num() == 1, "energy schedule completion");
        require(energyResult.at("optimized_cost").num() == 5 &&
                    energyResult.at("baseline_cost").num() == 50,
                "energy schedule cost comparison");
        require(energyResult.at("plans").asA()[0].at("allocations").asA()[0].at("slot").num() == 1,
                "energy schedule deadline selection");

        J deadlinein =
            J::O{{"slots",
                  J::A{J::O{{"id", 1}, {"capacity", 1}, {"price", 1}},
                       J::O{{"id", 2}, {"capacity", 1}, {"price", 10}}}},
                 {"vehicles",
                  J::A{J::O{{"id", 20}, {"energy", 1}, {"deadline_slot", 2}, {"max_power", 1}},
                       J::O{{"id", 10}, {"energy", 1}, {"deadline_slot", 1}, {"max_power", 1}}}}};
        auto deadlineResult = energy(deadlinein);
        require(deadlineResult.at("completed").num() == 2,
                "earlier-deadline request must retain its only eligible slot");
        require(deadlineResult.at("optimized_cost").num() == 11,
                "deadline-aware energy schedule cost");

        J recin = J::O{
            {"weights",
             J::O{
                 {"distance", 0}, {"wait", 0}, {"cost", 0}, {"duration", 0}, {"compatibility", 1}}},
            {"items",
             J::A{J::O{{"distance", 1}, {"compatible", false}},
                  J::O{{"distance", 10},
                       {"compatible", true},
                       {"wait_known", false},
                       {"price_known", false},
                       {"duration_known", false}}}}};
        auto rec = recommend(recin);
        require(rec.at("items").asA()[0].at("index").num() == 1,
                "recommender compatibility ranking");
        require(rec.at("items").asA()[0].at("score").num() == 100, "recommender score");
    } catch (const std::exception& error) {
        std::cerr << "C++ smoke test failed: " << error.what() << '\n';
        return 1;
    }
}
