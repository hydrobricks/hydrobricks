#ifndef HYDROBRICKS_BIND_POTENTIAL_RADIATION_H
#define HYDROBRICKS_BIND_POTENTIAL_RADIATION_H

#include <pybind11/pybind11.h>

/**
 * Bind the potential radiation kernel (PotentialRadiation.h) to numpy arrays.
 *
 * @param m The Python module.
 */
void BindPotentialRadiation(pybind11::module_& m);

#endif  // HYDROBRICKS_BIND_POTENTIAL_RADIATION_H
