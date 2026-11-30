// Sample for the trace tools: signatures full of standard-library types, and
// an exception thrown inside the standard library that nothing catches.
// Five orders are priced from a table. The fourth order names an item the
// table does not have: std::map::at() throws std::out_of_range in price_of(),
// five calls deep. A trace line of this program is several times as long as a
// line of the other samples, because the trace spells every parameter type in
// full (std::map<std::string, double> takes about 300 characters); the tools
// print such names in their short form.
#include <algorithm>
#include <cstdio>
#include <iostream>
#include <map>
#include <memory>
#include <ostream>
#include <set>
#include <string>
#include <sys/prctl.h>
#include <unordered_map>
#include <vector>

#define NOINLINE __attribute__((noinline))

struct Line {
    std::string item;
    int quantity;
};

struct Order {
    int id;
    std::vector<Line> lines;
};

using PriceTable = std::map<std::string, double>;

// A comparator that is not the default one: the tools must keep it in the name.
struct ByLength {
    bool operator()(const std::string& a, const std::string& b) const {
        return a.size() != b.size() ? a.size() < b.size() : a < b;
    }
};

NOINLINE double price_of(const PriceTable& prices, const std::string& item) {
    return prices.at(item); // throws std::out_of_range for an item that is not in the table
}

NOINLINE double line_total(const PriceTable& prices, const Line& line) {
    return price_of(prices, line.item) * line.quantity;
}

NOINLINE double order_total(const PriceTable& prices, const Order& order) {
    double total = 0;
    for (const Line& line : order.lines) {
        total += line_total(prices, line);
    }
    return total;
}

NOINLINE std::unique_ptr<PriceTable> load_prices(const std::unordered_map<std::string, std::vector<double>>& history) {
    auto prices = std::make_unique<PriceTable>();
    for (const auto& entry : history) {
        (*prices)[entry.first] = entry.second.back(); // the most recent price
    }
    return prices;
}

NOINLINE std::set<std::string> known_items(const PriceTable& prices) {
    std::set<std::string> items;
    for (const auto& entry : prices) {
        items.insert(entry.first);
    }
    return items;
}

// Called by std::min_element, so its call site lies in a standard header.
NOINLINE bool cheaper(const std::pair<const std::string, double>& a, const std::pair<const std::string, double>& b) {
    return a.second < b.second;
}

NOINLINE void print_report(std::ostream& out, const std::map<std::string, double, ByLength>& by_length) {
    for (const auto& entry : by_length) {
        out << entry.first << " " << entry.second << "\n";
    }
}

NOINLINE double run_billing(const PriceTable& prices, const std::vector<Order>& orders) {
    double sum = 0;
    for (const Order& order : orders) {
        sum += order_total(prices, order);
    }
    return sum;
}

int main() {
    prctl(PR_SET_DUMPABLE, 0); // the uncaught exception should not leave a core dump behind
    const std::unordered_map<std::string, std::vector<double>> history = {
        {"bolt-8", {0.10, 0.12}}, {"nut-8", {0.05}}, {"washer-8", {0.02, 0.02, 0.03}}, {"bracket-40", {1.90, 2.10}}};
    const std::unique_ptr<PriceTable> prices = load_prices(history);
    std::printf("%zu items known\n", known_items(*prices).size());
    std::printf("cheapest: %s\n", std::min_element(prices->begin(), prices->end(), cheaper)->first.c_str());
    print_report(std::cout, std::map<std::string, double, ByLength>(prices->begin(), prices->end()));

    const std::vector<Order> orders = {
        {1001, {{"bolt-8", 40}, {"nut-8", 40}}},
        {1002, {{"washer-8", 100}}},
        {1003, {{"bracket-40", 4}, {"bolt-8", 16}, {"nut-8", 16}}},
        {1004, {{"bolt-8", 8}, {"gasket-12", 2}}}, // gasket-12 is not in the price table
        {1005, {{"nut-8", 500}}}};
    std::printf("total %.2f\n", run_billing(*prices, orders));
    return 0;
}
