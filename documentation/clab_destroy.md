# clab_destroy.py

Wrapper script for containerlab workflows. Automates running get_clab_config.py before executing containerlab destroy.

## Overview

This script wrappes the "containerlab destroy" command and ensures that the device configurations have been backed up before destroy is executed.

get_clab_config.py asks which nodes to include in the backup. The selection only applies to the backup:
the whole lab is destroyed, including the nodes without a backup. If the backup fails or is stopped,
the script asks whether to destroy the lab anyway.

## Requirements

- get_clab_config.py
- tbd

## Usage

From inside your Containerlab lab directory:

python3 clab_destroy.py

## Author
Stephan Baenisch <stephan@baenisch.de>