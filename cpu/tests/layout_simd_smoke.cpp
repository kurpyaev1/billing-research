#include "cpu_research/layout_simd_experiment.hpp"

#include <cstddef>
#include <cstdint>
#include <iostream>
#include <limits>
#include <span>
#include <stdexcept>
#include <string>
#include <typeinfo>
#include <vector>

namespace {
using cpu_research::TariffInput;
namespace ex = cpu_research::experimental;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

std::vector<std::int64_t> expected(std::span<const TariffInput> data) {
    std::vector<std::int64_t> answer;
    answer.reserve(data.size());
    for (const auto& row : data) answer.push_back(cpu_research::calculate_charge(row));
    return answer;
}

void match(std::span<const TariffInput> data) {
    const auto reference = expected(data);
    const auto soa = cpu_research::make_soa(data);
    for (int mode = 0; mode < 4; ++mode) {
        std::vector<std::int64_t> output(data.size(), -42);
        switch (mode) {
        case 0: ex::calculate_aos_scalar_opt(data, output); break;
        case 1: ex::calculate_soa_scalar_opt(soa, output); break;
        case 2: ex::calculate_aos_simd(data, output); break;
        case 3: ex::calculate_soa_simd(soa, output); break;
        }
        require(output == reference, "Value mismatch against reference");
    }
}

void check_prefix(std::span<const TariffInput> data,
                  const std::string& expected_message,
                  std::size_t good_count,
                  const std::type_info& expected_type) {
    const auto soa = cpu_research::make_soa(data);
    for (int mode = 0; mode < 4; ++mode) {
        std::vector<std::int64_t> output(data.size(), -42);
        bool caught = false;
        try {
            switch (mode) {
            case 0: ex::calculate_aos_scalar_opt(data, output); break;
            case 1: ex::calculate_soa_scalar_opt(soa, output); break;
            case 2: ex::calculate_aos_simd(data, output); break;
            case 3: ex::calculate_soa_simd(soa, output); break;
            }
        } catch (const std::exception& error) {
            caught = true;
            if (expected_message != error.what()) {
                // Diagnostic only: retain strict exception-message validation.
                // All cases pass good_count as the expected failing index.
                const auto& row = data[good_count];
                std::cerr << "Exception mismatch in stage 13.1 smoke:"
                          << " mode=" << mode
                          << " (0=aos_scalar_opt, 1=soa_scalar_opt,"
                             " 2=aos_simd, 3=soa_simd)"
                          << ", expected_first_error_index=" << good_count
                          << ", input={quantity=" << row.quantity
                          << ", price=" << row.unit_price_minor
                          << ", fee=" << row.fixed_fee_minor << "}"
                          << ", expected=\"" << expected_message << "\""
                          << ", actual=\"" << error.what() << "\"\n";
                throw std::runtime_error("Wrong exception message");
            }
            require(typeid(error) == expected_type, "Wrong exception type");
        }
        require(caught, "Expected exception");
        for (std::size_t i = 0; i < data.size(); ++i) {
            const auto value = i < good_count ? cpu_research::calculate_charge(data[i]) : -42;
            require(output[i] == value, "Wrong committed output prefix");
        }
    }
}

void run() {
    constexpr auto max = std::numeric_limits<std::int64_t>::max();
    match({});
    const std::vector<TariffInput> edge{
        {0, max, max}, {1, max, 0}, {max, 1, 0},
        {2, max / 2, 1}, {1, 0, max}, {0, 0, 0},
        {2'147'483'647, 2'147'483'647, 0},
        {2'147'483'648, 2, 0}, {1, 2'147'483'648, 5},
        {2'147'483'647, 2'147'483'647, 1},
    };
    match(edge);
    match(std::span<const TariffInput>(edge.data(), edge.size() - 1));
    std::vector<TariffInput> values;
    for (std::size_t i = 0; i < 10'003; ++i) {
        values.push_back({static_cast<std::int64_t>(i % 113),
                          static_cast<std::int64_t>((i * 37) % 1'000'000),
                          static_cast<std::int64_t>((i * 17) % 300)});
    }
    match(values);

    const TariffInput good{7, 100, 4};
    const TariffInput negative{-1, 4, 0};
    const TariffInput bad_mul{max, 2, 0};
    const TariffInput bad_add{1, max, 1};
    const TariffInput fast_bad_add{2'147'483'647, 2'147'483'647, max};
    for (const auto& invalid : std::vector<TariffInput>{negative, bad_mul, bad_add, fast_bad_add}) {
        std::string message;
        const std::type_info* expected_type = nullptr;
        try { (void)cpu_research::calculate_charge(invalid); }
        catch (const std::exception& error) {
            message = error.what();
            expected_type = &typeid(error);
        }
        require(expected_type != nullptr && !message.empty(), "Broken invalid fixture");
        check_prefix(std::vector<TariffInput>{invalid, good}, message, 0, *expected_type);
        check_prefix(std::vector<TariffInput>{good, invalid, good}, message, 1, *expected_type);
        check_prefix(std::vector<TariffInput>{good, good, invalid, good}, message, 2, *expected_type);
    }
    const auto soa = cpu_research::make_soa(edge);
    std::vector<std::int64_t> short_output(edge.size() - 1);
    for (const auto& mode : {0, 1, 2, 3}) {
        bool caught = false;
        try {
            switch (mode) {
            case 0: ex::calculate_aos_scalar_opt(edge, short_output); break;
            case 1: ex::calculate_soa_scalar_opt(soa, short_output); break;
            case 2: ex::calculate_aos_simd(edge, short_output); break;
            case 3: ex::calculate_soa_simd(soa, short_output); break;
            }
        } catch (const std::invalid_argument&) { caught = true; }
        require(caught, "Output size error not detected");
    }
    auto malformed = soa;
    malformed.fixed_fees_minor.pop_back();
    bool caught = false;
    std::vector<std::int64_t> output(edge.size());
    try { ex::calculate_soa_simd(malformed, output); }
    catch (const std::invalid_argument&) { caught = true; }
    require(caught, "SoA column size error not detected");
}
} // namespace

int main() {
    try {
        run();
        std::cout << "CP1 stage 13.1 smoke: PASS\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "CP1 stage 13.1 smoke: FAIL: " << e.what() << '\n';
        return 1;
    }
}
