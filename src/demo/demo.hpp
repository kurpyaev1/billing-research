#pragma once

#include <cstddef>
#include <string_view>

namespace demo {

enum class Topic { layout = 3, locality, branch, simd, threads };

// End of input closes the entire session, including nested menus.
struct EndOfInput {};
int choice(std::string_view prompt, int maximum);
void experiment(Topic topic, std::size_t count);
void quiz();

}  // namespace demo
