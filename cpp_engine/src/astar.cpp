#include "engine.h"
// A* uses the shared validated adjacency-list search with an admissible
// Euclidean heuristic. Dijkstra uses the same core with a zero heuristic.
J astar(const J& input) {
    return shortest(input, true);
}
