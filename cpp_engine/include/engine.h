#pragma once
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

struct J {
    using A = std::vector<J>;
    using O = std::map<std::string, J>;
    enum Type { NIL, BOOL, NUMBER, STRING, ARRAY, OBJECT };
    Type type = NIL;
    bool b = false;
    double n = 0;
    std::string s;
    A a;
    O o;
    J() = default;
    J(double x) : type(NUMBER), n(x) {}
    J(int x) : type(NUMBER), n(x) {}
    J(bool x) : type(BOOL), b(x) {}
    J(const char* x) : type(STRING), s(x) {}
    J(std::string x) : type(STRING), s(std::move(x)) {}
    J(A x) : type(ARRAY), a(std::move(x)) {}
    J(O x) : type(OBJECT), o(std::move(x)) {}
    bool object() const {
        return type == OBJECT;
    }
    bool array() const {
        return type == ARRAY;
    }
    const O& asO() const {
        return o;
    }
    const A& asA() const {
        return a;
    }
    std::string str(std::string d = "") const {
        return type == STRING ? s : d;
    }
    double num(double d = 0) const {
        return type == NUMBER ? n : d;
    }
    bool boolean(bool d = false) const {
        return type == BOOL ? b : d;
    }
    const J& at(const std::string& k) const {
        static J nil;
        auto& i = asO();
        auto x = i.find(k);
        return x == i.end() ? nil : x->second;
    }
};
J parse(const std::string&);
std::string dump(const J&);
J shortest(const J&, bool astar);
J astar(const J&);
J schedule(const J&);
J flow(const J&);
J energy(const J&);
J recommend(const J&);
