import configparser
import os
import re
from typing import Any, List

# Add package: Vitis Python CLI
# import vitis # type: ignore

from vitis_logging import Logger
from vitis_paths import read_config, HDL_DATA_PATH, get_library_path, get_driver_path


vitis_client = Any

log = Logger("platform")


def _edit_bsp_yaml_value(bsp_yaml_path: str, param_name: str, new_value: str) -> bool:
    """
    Directly edit a value in bsp.yaml file.

    This is a workaround for domain.set_config() API in Vitis 2024.1 seemingly not working.

    The parameter name is matched without regard to case. configparser
    lowercases option names, so a domain .conf line such as
    `param_XILTIMER_tick_timer = ps7_scutimer_0` arrives here as
    'xiltimer_tick_timer', while bsp.yaml spells it 'XILTIMER_tick_timer'.

    Args:
        bsp_yaml_path: Path to the bsp.yaml file
        param_name: Parameter name (e.g., 'proc_extra_compiler_flags', 'standalone_stdin')
        new_value: New value to set

    Returns:
        True if bsp.yaml has the parameter and its value was set, False if it
        has no parameter of that name.
    """
    with open(bsp_yaml_path, 'r') as f:
        content = f.read()

    key = f'{param_name}:'.lower()
    lines = content.split('\n')
    new_lines = []
    in_target_param = False
    found = False

    for line in lines:
        if key in line.lower():
            in_target_param = True
            new_lines.append(line)
        elif in_target_param and 'value:' in line:
            indent = len(line) - len(line.lstrip())
            new_lines.append(' ' * indent + f"value: '{new_value}'")
            in_target_param = False
            found = True
        else:
            new_lines.append(line)

    final_lines = []
    for line in new_lines:
        if line.startswith('config:'):
            final_lines.append('config: reconfig')
        else:
            final_lines.append(line)

    with open(bsp_yaml_path, 'w') as f:
        f.write('\n'.join(final_lines))

    return found


class VitisPlatformDomain(object):

    def __init__(self, client: vitis_client, platform_name: str, name: str,
                 display_name: str, processor_instance: str,
                 config: configparser.ConfigParser, workspace_path: str):
        self.__client = client
        self.__platform_name = platform_name
        self.__name = name
        self.__display_name = display_name
        self.__processor_instance = processor_instance
        self.__config = config
        self.__workspace_path = workspace_path

    @property
    def os_name(self) -> str:
        """OS configured for this domain (e.g. 'standalone', 'freertos')."""
        return self.__config.get("domain", "OS")

    def __get_bsp_yaml_path(self) -> str:
        """Get the path to the bsp.yaml file for this domain."""
        return os.path.join(
            self.__workspace_path,
            self.__platform_name,
            self.__processor_instance,
            f"{self.__name}",
            "bsp",
            "bsp.yaml"
        )


    def create(self) -> None:
        platform = self.__client.get_component( # type: ignore
            name=self.__platform_name
        )
        platform.add_domain(
            cpu = self.__processor_instance,
            os = self.__config.get("domain", "OS"),
            name = self.__name,
            display_name = self.__display_name,
        )


    def configure(self) -> None:
        """Configure the domain with compiler, OS, library, and driver settings."""
        log.info(f"Configuring domain {self.__name}")

        platform = self.__client.get_component( # type: ignore
            name=self.__platform_name
        )
        domain = platform.get_domain(name=self.__name)

        self.__configure_compiler(domain)
        self.__configure_os(domain)
        self.__configure_libraries(domain)
        self.__configure_drivers(domain)

        try:
            log.debug(f"Regenerating BSP for domain {self.__name}")
            domain.regenerate()
            log.info(f"Successfully regenerated BSP for domain {self.__name}")
        except Exception as e:
            log.error(f"Failed to regenerate BSP for domain {self.__name}: {e}")


    def __configure_compiler(self, domain) -> None:
        """Configure compiler settings using direct YAML editing (workaround for broken API)."""
        if not self.__config.has_section("compiler"):
            return

        if self.__config.has_option("compiler", "flags"):
            flags = self.__config.get("compiler", "flags")
            log.debug(f"Setting compiler flags: {flags}")
            try:
                bsp_yaml_path = self.__get_bsp_yaml_path()
                if _edit_bsp_yaml_value(bsp_yaml_path, "proc_extra_compiler_flags", f" {flags}"):
                    log.debug(f"Successfully set compiler flags: {flags}")
                else:
                    log.error(f"Failed to set compiler flags '{flags}': {bsp_yaml_path}"
                              " has no parameter proc_extra_compiler_flags")
            except Exception as e:
                log.error(f"Failed to set compiler flags '{flags}': {e}")
                raise


    def __configure_os(self, domain) -> None:
        """Configure OS/BSP settings using direct YAML editing (workaround for broken API)."""
        if not self.__config.has_section("os"):
            return

        os_name = self.__config.get("domain", "OS")
        bsp_yaml_path = self.__get_bsp_yaml_path()

        if self.__config.has_option("os", "stdin"):
            stdin = self.__config.get("os", "stdin")
            log.debug(f"Setting stdin to {stdin}")
            try:
                if _edit_bsp_yaml_value(bsp_yaml_path, f"{os_name}_stdin", stdin):
                    log.debug(f"Successfully set stdin to {stdin}")
                else:
                    log.error(f"Failed to set stdin to '{stdin}': {bsp_yaml_path}"
                              f" has no parameter {os_name}_stdin")
            except Exception as e:
                log.error(f"Failed to set stdin to '{stdin}': {e}")
                raise

        if self.__config.has_option("os", "stdout"):
            stdout = self.__config.get("os", "stdout")
            log.debug(f"Setting stdout to {stdout}")
            try:
                if _edit_bsp_yaml_value(bsp_yaml_path, f"{os_name}_stdout", stdout):
                    log.debug(f"Successfully set stdout to {stdout}")
                else:
                    log.error(f"Failed to set stdout to '{stdout}': {bsp_yaml_path}"
                              f" has no parameter {os_name}_stdout")
            except Exception as e:
                log.error(f"Failed to set stdout to '{stdout}': {e}")
                raise


    def __configure_libraries(self, domain) -> None:
        """Configure libraries from numbered [library_N] sections."""
        library_sections = [s for s in self.__config.sections() if re.match(r"library_\d+", s)]

        for section in sorted(library_sections):
            if not self.__config.has_option(section, "name"):
                log.warning(f"Library section [{section}] missing required field 'name', skipping")
                continue

            lib_name = self.__config.get(section, "name")

            if self.__config.has_option(section, "version"):
                lib_version = self.__config.get(section, "version")
                try:
                    lib_path = get_library_path(lib_name, lib_version)
                    log.debug(f"Adding library {lib_name}_{lib_version} from {lib_path}")
                    domain.set_lib(lib_name=lib_name, path=lib_path)
                    log.debug(f"Successfully added library {lib_name}_{lib_version}")
                except FileNotFoundError as e:
                    log.error(f"Failed to add library {lib_name}_{lib_version}: {e}")
                    continue
                except Exception as e:
                    log.error(f"Failed to set library {lib_name}_{lib_version}: {e}")
                    continue

            elif self.__config.has_option(section, "enabled"):
                enabled = self.__config.getboolean(section, "enabled")
                if not enabled:
                    try:
                        log.debug(f"Removing library {lib_name}")
                        domain.remove_lib(lib_name=lib_name)
                        log.debug(f"Successfully removed library {lib_name}")
                    except Exception as e:
                        log.error(f"Failed to remove library {lib_name}: {e}")
                        continue

            for option in self.__config.options(section):
                if option.startswith("param_"):
                    param_name = option[6:]  # Remove 'param_' prefix
                    param_value = self.__config.get(section, option)
                    log.debug(f"Setting {lib_name} parameter {param_name} = {param_value}")
                    try:
                        bsp_yaml_path = self.__get_bsp_yaml_path()
                        if _edit_bsp_yaml_value(bsp_yaml_path, param_name, param_value):
                            log.debug(f"Successfully set {lib_name} parameter {param_name} = {param_value}")
                        else:
                            log.error(f"Failed to set {lib_name} parameter {param_name}:"
                                      f" {bsp_yaml_path} has no parameter of that name")
                    except Exception as e:
                        log.error(f"Failed to set {lib_name} parameter {param_name}: {e}")
                        continue


    def __configure_drivers(self, domain) -> None:
        """Configure driver versions from numbered [driver_N] sections."""
        driver_sections = [s for s in self.__config.sections() if re.match(r"driver_\d+", s)]

        for section in sorted(driver_sections):
            if not self.__config.has_option(section, "name"):
                log.warning(f"Driver section [{section}] missing required field 'name', skipping")
                continue

            if not self.__config.has_option(section, "version"):
                log.warning(f"Driver section [{section}] missing required field 'version', skipping")
                continue

            driver_name = self.__config.get(section, "name")
            driver_version = self.__config.get(section, "version")

            try:
                driver_path = get_driver_path(driver_name, driver_version)
                log.debug(f"Updating driver {driver_name} to version {driver_version}")
                domain.update_path(
                    option="DRIVER",
                    name=driver_name,
                    new_path=driver_path
                )
                log.debug(f"Successfully updated driver {driver_name} to version {driver_version}")
            except FileNotFoundError as e:
                log.error(f"Failed to update driver {driver_name}_{driver_version}: {e}")
            except Exception as e:
                log.error(f"Failed to update driver {driver_name} to version {driver_version}: {e}")


    def build(self) -> None:
        """Build the domain BSP."""
        log.info(f"Building domain {self.__name}")
        platform = self.__client.get_component( # type: ignore
            name=self.__platform_name
        )
        domain = platform.get_domain(name=self.__name)
        log.debug(f"Executing Vitis build in workspace '{self.__workspace_path}': domain.build() for '{self.__name}'")
        status = domain.build()
        log.info(f"Domain {self.__name} build completed with status: {status}")
        return status



class VitisPlatform(object):

    def __init__(self, client: vitis_client, name: str, description: str,
                 config_folder: str, config: str, workspace_path: str) -> None:
        log.info(f"Defining a Platform Project with name {name}")
        self.__client = client
        self.__name = name
        self.__description = description
        self.__config_folder = config_folder
        self.__config = read_config(config_folder, config)
        self.__workspace_path = workspace_path
        self.__platform = None
        self.__domains: List[VitisPlatformDomain] = []
        self.__add_domain(
            self.__config.get("domain", "NAME"),
            self.__config.get("domain", "DISPLAY_NAME"),
            self.__config.get("domain", "PROCESSOR_INSTANCE"),
            read_config(self.__config_folder, self.__config.get("domain", "CONFIG")),
        )
        additional_domains = [name for name in list(self.__config.sections()) if re.match(r"domain_\d+", name)]
        for domain in additional_domains:
            self.__add_domain(
                self.__config.get(domain, "NAME"),
                self.__config.get(domain, "DISPLAY_NAME"),
                self.__config.get(domain, "PROCESSOR_INSTANCE"),
                read_config(self.__config_folder, self.__config.get(domain, "CONFIG")),
            )



    def __source_xsa(self) -> None:
        xsa_path = os.path.join(HDL_DATA_PATH, f"{self.__config.get('flow', 'XSA')}.xsa")
        log.debug(f"Sourcing the platform project from XSA file {xsa_path}")

        has_boot_components = self.__config.getboolean("boot", "BOOT_COMPONENTS", fallback=True)

        first_domain_name = self.__config.get("domain", "NAME")
        first_domain_os = self.__domains[0].os_name
        first_domain_cpu = self.__config.get("domain", "PROCESSOR_INSTANCE")

        self.__platform = self.__client.create_platform_component( # type: ignore
            name = f"{self.__name}_platform",
            hw_design = xsa_path,
            os = first_domain_os,
            cpu = first_domain_cpu,
            domain_name = first_domain_name,
            no_boot_bsp = not has_boot_components,
        )


    def __source_fixed(self):
        raise NotImplementedError("Creating a platform project from a fixed source not yet supported")


    def __source_platform(self):
        raise NotImplementedError("Creating a platform project from an existing platform project not yet supported")


    def __source_map(self, source: str) -> None:
        source_map = {
            "xsa": self.__source_xsa,
            "fixed": self.__source_fixed,
            "platform": self.__source_platform,
        }
        source_map[source]()


    def __add_domain(self, name: str, display_name: str, processor_instance: str,
                     config: configparser.ConfigParser) -> None:
        new_domain = VitisPlatformDomain(
            client = self.__client,
            platform_name = f"{self.__name}_platform",
            name = name,
            display_name = display_name,
            processor_instance = processor_instance,
            config = config,
            workspace_path = self.__workspace_path,
        )
        self.__domains.append(new_domain)


    def __create_fsbl(self) -> None:
        has_boot_components = self.__config.getboolean("boot", "BOOT_COMPONENTS")
        if has_boot_components:
            self.__platform.generate_boot_bsp( # type: ignore
                target_processor=""
            )
        else:
            raise NotImplementedError("Ability to add custom FSBLs not yet supported")


    def create(self) -> None:
        log.info(f"Attempting to create platform project {self.__name}")
        # Note: create_platform_component() automatically creates the first domain
        #       when os, cpu, and domain_name parameters are provided
        self.__source_map(self.__config.get("flow", "SOURCE"))

        for i in range(1, len(self.__domains)):
            self.__domains[i].create()

        self.__platform = self.__client.get_component( # type: ignore
            name=f"{self.__name}_platform"
        )

        for domain in self.__domains:
            domain.configure()


    def build(self) -> None:
        """Build the platform and all domains."""
        log.info(f"Building platform {self.__name}")
        platform = self.__client.get_component( # type: ignore
            name=f"{self.__name}_platform"
        )
        log.debug(f"Vitis build in '{self.__workspace_path}': platform.build() for '{self.__name}_platform'")
        status = platform.build()
        log.info(f"Platform {self.__name} build completed with status: {status}")
        return status
