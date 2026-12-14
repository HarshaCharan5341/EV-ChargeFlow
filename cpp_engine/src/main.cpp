#include <cmath>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>

#include "engine.h"

namespace {
class Parser {
   public:
    explicit Parser(const std::string& input) : input_(input) {}

    J parse() {
        J result = value(0);
        whitespace();
        if (position_ != input_.size())
            fail("trailing JSON data");
        return result;
    }

   private:
    const std::string& input_;
    size_t position_ = 0;
    static constexpr size_t max_depth_ = 128;

    [[noreturn]] void fail(const char* message) const {
        throw std::runtime_error(message);
    }

    void whitespace() {
        while (position_ < input_.size() &&
               (input_[position_] == ' ' || input_[position_] == '\t' ||
                input_[position_] == '\n' || input_[position_] == '\r')) {
            ++position_;
        }
    }

    char take() {
        if (position_ >= input_.size())
            fail("unexpected end of JSON");
        return input_[position_++];
    }

    bool consume(char expected) {
        if (position_ < input_.size() && input_[position_] == expected) {
            ++position_;
            return true;
        }
        return false;
    }

    static void append_utf8(std::string& output, unsigned int codepoint) {
        if (codepoint <= 0x7f) {
            output.push_back(static_cast<char>(codepoint));
        } else if (codepoint <= 0x7ff) {
            output.push_back(static_cast<char>(0xc0 | (codepoint >> 6)));
            output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        } else if (codepoint <= 0xffff) {
            output.push_back(static_cast<char>(0xe0 | (codepoint >> 12)));
            output.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
            output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        } else {
            output.push_back(static_cast<char>(0xf0 | (codepoint >> 18)));
            output.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3f)));
            output.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
            output.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
        }
    }

    unsigned int hex_quad() {
        unsigned int value = 0;
        for (int n = 0; n < 4; ++n) {
            const char c = take();
            value <<= 4;
            if (c >= '0' && c <= '9')
                value |= static_cast<unsigned int>(c - '0');
            else if (c >= 'a' && c <= 'f')
                value |= static_cast<unsigned int>(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F')
                value |= static_cast<unsigned int>(c - 'A' + 10);
            else
                fail("invalid Unicode escape");
        }
        return value;
    }

    std::string string() {
        if (take() != '"')
            fail("expected JSON string");
        std::string output;
        while (true) {
            const unsigned char c = static_cast<unsigned char>(take());
            if (c == '"')
                return output;
            if (c < 0x20)
                fail("unescaped control character in JSON string");
            if (c != '\\') {
                output.push_back(static_cast<char>(c));
                continue;
            }
            switch (take()) {
                case '"':
                    output.push_back('"');
                    break;
                case '\\':
                    output.push_back('\\');
                    break;
                case '/':
                    output.push_back('/');
                    break;
                case 'b':
                    output.push_back('\b');
                    break;
                case 'f':
                    output.push_back('\f');
                    break;
                case 'n':
                    output.push_back('\n');
                    break;
                case 'r':
                    output.push_back('\r');
                    break;
                case 't':
                    output.push_back('\t');
                    break;
                case 'u': {
                    unsigned int codepoint = hex_quad();
                    if (codepoint >= 0xd800 && codepoint <= 0xdbff) {
                        if (take() != '\\' || take() != 'u')
                            fail("invalid Unicode surrogate pair");
                        const unsigned int low = hex_quad();
                        if (low < 0xdc00 || low > 0xdfff)
                            fail("invalid Unicode surrogate pair");
                        codepoint = 0x10000 + ((codepoint - 0xd800) << 10) + (low - 0xdc00);
                    } else if (codepoint >= 0xdc00 && codepoint <= 0xdfff) {
                        fail("unexpected low Unicode surrogate");
                    }
                    append_utf8(output, codepoint);
                    break;
                }
                default:
                    fail("invalid JSON string escape");
            }
        }
    }

    void literal(const char* expected) {
        while (*expected) {
            if (take() != *expected++)
                fail("invalid JSON literal");
        }
    }

    J number() {
        const size_t begin = position_;
        consume('-');
        if (consume('0')) {
            if (position_ < input_.size() && input_[position_] >= '0' && input_[position_] <= '9')
                fail("leading zero in JSON number");
        } else {
            if (position_ >= input_.size() || input_[position_] < '1' || input_[position_] > '9')
                fail("invalid JSON number");
            while (position_ < input_.size() && input_[position_] >= '0' &&
                   input_[position_] <= '9')
                ++position_;
        }
        if (consume('.')) {
            const size_t fraction = position_;
            while (position_ < input_.size() && input_[position_] >= '0' &&
                   input_[position_] <= '9')
                ++position_;
            if (fraction == position_)
                fail("invalid JSON fraction");
        }
        if (position_ < input_.size() && (input_[position_] == 'e' || input_[position_] == 'E')) {
            ++position_;
            if (position_ < input_.size() && (input_[position_] == '+' || input_[position_] == '-'))
                ++position_;
            const size_t exponent = position_;
            while (position_ < input_.size() && input_[position_] >= '0' &&
                   input_[position_] <= '9')
                ++position_;
            if (exponent == position_)
                fail("invalid JSON exponent");
        }
        try {
            size_t parsed = 0;
            const double result = std::stod(input_.substr(begin, position_ - begin), &parsed);
            if (parsed != position_ - begin || !std::isfinite(result))
                fail("JSON number is out of range");
            return J(result);
        } catch (const std::exception&) {
            fail("invalid or out-of-range JSON number");
        }
    }

    J value(size_t depth) {
        if (depth > max_depth_)
            fail("JSON nesting limit exceeded");
        whitespace();
        if (position_ >= input_.size())
            fail("unexpected end of JSON");
        const char c = input_[position_];
        if (c == '"')
            return J(string());
        if (c == '{') {
            ++position_;
            J::O object;
            whitespace();
            if (consume('}'))
                return object;
            while (true) {
                whitespace();
                if (position_ >= input_.size() || input_[position_] != '"')
                    fail("expected JSON object key");
                std::string key = string();
                whitespace();
                if (take() != ':')
                    fail("expected colon after JSON object key");
                object[key] = value(depth + 1);
                whitespace();
                if (consume('}'))
                    return object;
                if (take() != ',')
                    fail("expected comma in JSON object");
            }
        }
        if (c == '[') {
            ++position_;
            J::A array;
            whitespace();
            if (consume(']'))
                return array;
            while (true) {
                array.push_back(value(depth + 1));
                whitespace();
                if (consume(']'))
                    return array;
                if (take() != ',')
                    fail("expected comma in JSON array");
            }
        }
        if (c == 't') {
            literal("true");
            return J(true);
        }
        if (c == 'f') {
            literal("false");
            return J(false);
        }
        if (c == 'n') {
            literal("null");
            return J();
        }
        return number();
    }
};

std::string escape_json(const std::string& input) {
    static const char hex[] = "0123456789abcdef";
    std::string output = "\"";
    for (unsigned char c : input) {
        switch (c) {
            case '"':
                output += "\\\"";
                break;
            case '\\':
                output += "\\\\";
                break;
            case '\b':
                output += "\\b";
                break;
            case '\f':
                output += "\\f";
                break;
            case '\n':
                output += "\\n";
                break;
            case '\r':
                output += "\\r";
                break;
            case '\t':
                output += "\\t";
                break;
            default:
                if (c < 0x20) {
                    output += "\\u00";
                    output.push_back(hex[c >> 4]);
                    output.push_back(hex[c & 0x0f]);
                } else {
                    output.push_back(static_cast<char>(c));
                }
        }
    }
    output.push_back('"');
    return output;
}

std::string dump_json(const J& value) {
    if (value.type == J::NIL)
        return "null";
    if (value.type == J::BOOL)
        return value.boolean() ? "true" : "false";
    if (value.type == J::NUMBER) {
        if (!std::isfinite(value.num()))
            throw std::runtime_error("cannot encode a non-finite JSON number");
        std::ostringstream output;
        output << std::setprecision(17) << value.num();
        return output.str();
    }
    if (value.type == J::STRING)
        return escape_json(value.str());
    if (value.array()) {
        std::string output = "[";
        bool first = true;
        for (const auto& item : value.asA()) {
            if (!first)
                output += ',';
            first = false;
            output += dump_json(item);
        }
        return output + ']';
    }
    std::string output = "{";
    bool first = true;
    for (const auto& item : value.asO()) {
        if (!first)
            output += ',';
        first = false;
        output += escape_json(item.first) + ':' + dump_json(item.second);
    }
    return output + '}';
}
}  // namespace

J parse(const std::string& input) {
    return Parser(input).parse();
}
std::string dump(const J& value) {
    return dump_json(value);
}

int main() {
    try {
        std::ostringstream input;
        input << std::cin.rdbuf();
        const std::string raw = input.str();
        if (raw.size() > 8'000'000)
            throw std::runtime_error("input too large");
        J root = parse(raw);
        const std::string algorithm = root.at("algorithm").str();
        J output;
        if (algorithm == "dijkstra")
            output = shortest(root, false);
        else if (algorithm == "astar")
            output = astar(root);
        else if (algorithm == "schedule")
            output = schedule(root);
        else if (algorithm == "min_cost_flow")
            output = flow(root);
        else if (algorithm == "energy_schedule")
            output = energy(root);
        else if (algorithm == "recommend")
            output = recommend(root);
        else
            throw std::runtime_error("unsupported algorithm");
        std::cout << dump(output) << '\n';
    } catch (const std::exception& error) {
        std::cout << dump(J::O{{"success", false}, {"error", std::string(error.what())}}) << '\n';
        return 0;
    }
    return 0;
}
