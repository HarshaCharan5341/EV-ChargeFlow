#include <algorithm>
#include <chrono>
#include <cmath>
#include <queue>
#include <unordered_map>

#include "engine.h"
J shortest(const J& in, bool useA) {
    using Clock = std::chrono::steady_clock;
    auto begin = Clock::now();
    int src = (int)in.at("source").num(-1), dst = (int)in.at("destination").num(-1);
    if (src < 0 || dst < 0 || !in.at("nodes").array() || in.at("nodes").asA().size() > 20000 ||
        in.at("edges").asA().size() > 100000)
        throw std::runtime_error("invalid graph input");
    std::unordered_map<int, std::pair<double, double>> xy;
    for (auto& n : in.at("nodes").asA()) {
        int id = (int)n.at("id").num(-1);
        if (id < 0 || n.at("x").type != J::NUMBER || n.at("y").type != J::NUMBER ||
            !std::isfinite(n.at("x").num()) || !std::isfinite(n.at("y").num()))
            throw std::runtime_error("invalid node coordinates");
        xy[id] = {n.at("x").num(), n.at("y").num()};
    }
    if (!xy.count(src) || !xy.count(dst))
        throw std::runtime_error("source or destination missing");
    using E = std::pair<int, double>;
    std::unordered_map<int, std::vector<E>> g;
    for (auto& e : in.at("edges").asA()) {
        int a = (int)e.at("from").num(-1), b = (int)e.at("to").num(-1);
        double w = e.at("weight").num(-1);
        if (!xy.count(a) || !xy.count(b) || w <= 0 || !std::isfinite(w))
            throw std::runtime_error("invalid edge");
        if (useA && std::hypot(xy[a].first - xy[b].first, xy[a].second - xy[b].second) > w + 1e-9)
            throw std::runtime_error(
                "A* edge weight must be at least the Euclidean distance between its nodes");
        g[a].push_back({b, w});
        if (!e.at("directed").boolean(false))
            g[b].push_back({a, w});
    }
    auto h = [&](int n) {
        if (!useA)
            return 0.;
        return std::hypot(xy[n].first - xy[dst].first, xy[n].second - xy[dst].second);
    };
    using Q = std::pair<double, int>;
    std::priority_queue<Q, std::vector<Q>, std::greater<Q>> q;
    std::unordered_map<int, double> d;
    std::unordered_map<int, int> prev;
    d[src] = 0;
    q.push({h(src), src});
    int expanded = 0;
    while (!q.empty()) {
        Q item = q.top();
        q.pop();
        int u = item.second;
        ++expanded;
        if (u == dst)
            break;
        for (auto edge : g[u]) {
            int v = edge.first;
            double w = edge.second;
            if (!d.count(v) || d[u] + w < d[v]) {
                d[v] = d[u] + w;
                prev[v] = u;
                q.push(Q(d[v] + h(v), v));
            }
        }
    }
    bool reach = d.count(dst);
    J::A path;
    if (reach) {
        for (int u = dst;; u = prev[u]) {
            path.emplace_back(u);
            if (u == src)
                break;
        }
        std::reverse(path.begin(), path.end());
    }
    double ms = std::chrono::duration<double, std::milli>(Clock::now() - begin).count();
    return J::O{{"success", true},
                {"algorithm", useA ? "astar" : "dijkstra"},
                {"reachable", reach},
                {"distance", reach ? d[dst] : -1},
                {"path", path},
                {"expanded_nodes", expanded},
                {"elapsed_ms", ms}};
}
