#include <chrono>
#include <cmath>
#include <limits>
#include <queue>
#include <vector>

#include "engine.h"
struct Edge {
    int to, rev, cap;
    double cost;
};
static void add(std::vector<std::vector<Edge>>& g, int a, int b, int cap, double cost) {
    Edge x{b, (int)g[b].size(), cap, cost}, y{a, (int)g[a].size(), 0, -cost};
    g[a].push_back(x);
    g[b].push_back(y);
}
J flow(const J& in) {
    using C = std::chrono::steady_clock;
    auto tm = C::now();
    auto ss = in.at("stations").asA(), dd = in.at("demands").asA();
    if (ss.size() > 2000 || dd.size() > 2000)
        throw std::runtime_error("flow input too large");
    int n = 2 + (int)dd.size() + (int)ss.size(), src = n - 2, sink = n - 1;
    std::vector<std::vector<Edge>> g(n);
    for (int i = 0; i < (int)dd.size(); ++i) {
        add(g, src, i, 1, 0);
        double en = dd[i].at("energy").num(1);
        auto costs = dd[i].at("costs").asA();
        auto compat = dd[i].at("compatible").asA();
        if (costs.size() != ss.size() || compat.size() != ss.size())
            throw std::runtime_error("station cost/compatibility dimension mismatch");
        for (int j = 0; j < (int)ss.size(); ++j)
            if (compat[j].boolean(false))
                add(g, i, (int)dd.size() + j, 1, std::max(0., costs[j].num()) * en);
    }
    for (int j = 0; j < (int)ss.size(); ++j)
        add(g, (int)dd.size() + j, sink, std::max(0, (int)ss[j].at("capacity").num()), 0);
    std::vector<double> pot(n), dist(n);
    std::vector<int> pv(n), pe(n);
    int sent = 0;
    double cost = 0;
    while (true) {
        std::fill(dist.begin(), dist.end(), std::numeric_limits<double>::infinity());
        dist[src] = 0;
        using Q = std::pair<double, int>;
        std::priority_queue<Q, std::vector<Q>, std::greater<Q>> q;
        q.push(Q(0, src));
        while (!q.empty()) {
            Q item = q.top();
            q.pop();
            double d = item.first;
            int u = item.second;
            if (d > dist[u] + 1e-12)
                continue;
            for (int i = 0; i < (int)g[u].size(); ++i) {
                auto& e = g[u][i];
                if (e.cap && dist[e.to] > d + e.cost + pot[u] - pot[e.to]) {
                    dist[e.to] = d + e.cost + pot[u] - pot[e.to];
                    pv[e.to] = u;
                    pe[e.to] = i;
                    q.push(Q(dist[e.to], e.to));
                }
            }
        }
        if (!std::isfinite(dist[sink]))
            break;
        for (int v = 0; v < n; ++v)
            if (std::isfinite(dist[v]))
                pot[v] += dist[v];
        for (int v = sink; v != src; v = pv[v]) {
            auto& e = g[pv[v]][pe[v]];
            --e.cap;
            ++g[v][e.rev].cap;
            cost += e.cost;
        }
        ++sent;
    }
    J::A assignments;
    for (int i = 0; i < (int)dd.size(); ++i) {
        int station = -1;
        for (auto& e : g[i])
            if (e.to >= (int)dd.size() && e.to < (int)dd.size() + (int)ss.size() && e.cap == 0) {
                station = (int)ss[e.to - (int)dd.size()].at("id").num(-1);
                break;
            }
        assignments.emplace_back(J::O{{"demand", dd[i].at("id")},
                                      {"station", station < 0 ? J() : J(station)},
                                      {"allocated", station >= 0}});
    }
    double ms = std::chrono::duration<double, std::milli>(C::now() - tm).count();
    return J::O{{"success", true},
                {"assignments", assignments},
                {"allocated", sent},
                {"total", (int)dd.size()},
                {"total_cost", cost},
                {"feasible", sent == (int)dd.size()},
                {"elapsed_ms", ms}};
}
