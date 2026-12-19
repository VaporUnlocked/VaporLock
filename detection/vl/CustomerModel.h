#pragma once

#include "Model.h"

namespace vaporlock::vl {

// The staged pair uses the canonical model.vl name. Its model.json describes
// expected content integrity. It does not authenticate the publisher.
Model loadCustomerModel(const std::filesystem::path& file);

} // namespace vaporlock::vl
