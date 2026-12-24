import argparse
import ipaddress
import logging
import os
import pathlib
import re
import shutil
import signal
import socket
import struct
import sys
import time

import requests
import urllib3

logging.basicConfig(
    format='%(asctime)s - %(levelname)-10s - %(message)s',
)

DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_WAIT_TIME = 300
HTTP_TIMEOUT = 13

MAC_ADDRESS = re.compile(r"^[0-9a-f]{2}([:-][0-9a-f]{2}){5}$", re.IGNORECASE)
ARP_TABLE = "/proc/net/arp"
ROUTE_TABLE = "/proc/net/route"
ARP_WAIT = 2
MAX_NETWORK_SIZE = 256

logger = logging.getLogger(__name__)

timeformat = "%Y-%m-%d %H:%M"


class CameraNotFound(Exception):
    pass


def local_networks():
    """The IPv4 networks this machine is directly connected to, largest ones left out."""
    networks = []
    with open(ROUTE_TABLE) as f:
        next(f)
        for line in f:
            fields = line.split()
            destination, gateway, mask = (socket.inet_ntoa(struct.pack("=L", int(fields[i], 16))) for i in (1, 2, 7))
            if gateway != "0.0.0.0" or destination == "0.0.0.0":
                continue
            network = ipaddress.ip_network(f"{destination}/{mask}")
            if network.num_addresses <= MAX_NETWORK_SIZE and network not in networks:
                networks.append(network)
    return networks


def arp_lookup(mac):
    """The IPv4 address the kernel's neighbour table has for a MAC address, if any."""
    with open(ARP_TABLE) as f:
        next(f)
        for line in f:
            fields = line.split()
            if len(fields) >= 4 and fields[3].lower() == mac and int(fields[2], 16) & 0x2:
                return fields[0]
    return None


def find_by_mac(mac, network=None):
    """The IPv4 address of the device with this MAC address on a directly connected network."""
    mac = mac.lower().replace("-", ":")
    try:
        address = arp_lookup(mac)
        if address is None:
            networks = [network] if network else local_networks()
            logger.debug(f"{mac} is not in the neighbour table, asking on {', '.join(map(str, networks)) or 'no network'}")
            # An empty datagram to every address makes the kernel ask who has it.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                for n in networks:
                    for host in n.hosts():
                        try:
                            s.sendto(b"", (str(host), 9))
                        except OSError:
                            pass
            time.sleep(ARP_WAIT)
            address = arp_lookup(mac)
    except OSError as e:
        raise CameraNotFound(f"Cannot look up MAC address {mac} on this system: {e}")
    if address is None:
        raise CameraNotFound(f"Camera {mac} not found on {', '.join(map(str, networks)) or 'any directly connected network'}")
    return address


def sig_handler(signalnum, frame):
    logging.debug(f"Caught signal {signalnum}: {frame}")
    logging.info("Exiting program.")
    exit()


if __name__ == '__main__':

    signal.signal(signal.SIGTERM, sig_handler)
    signal.signal(signal.SIGINT, sig_handler)

    parser = argparse.ArgumentParser(description="Download files from BlackVue camera")
    parser.add_argument("destination", help="the download directory")
    parser.add_argument("host", help="the IP/hostname of the camera, or its MAC address")
    parser.add_argument("--network", default=os.environ.get("NETWORK"),
                        help="where to look for a MAC address, e.g. 192.168.0.0/24 "
                             "(default: the networks this machine is directly connected to)")
    parser.add_argument("--wait_time", default=os.environ.get("WAIT_TIME", DEFAULT_WAIT_TIME))
    parser.add_argument("--log_level", default=os.environ.get("LOG_LEVEL", DEFAULT_LOG_LEVEL))

    args = parser.parse_args()

    logger.setLevel(args.log_level)

    logger.info("Running program.")

    by_mac = MAC_ADDRESS.match(args.host) is not None
    network = None
    if args.network:
        try:
            network = ipaddress.ip_network(args.network, strict=False)
        except ValueError as ve:
            logger.error(f"Bad --network: {ve}")
            sys.exit(1)
    address = None

    if not os.path.isdir(args.destination):
        logger.error(f"Destination directory {args.destination} does not exist.")
        sys.exit(1)

    while True:

        logger.debug("Starting run.")

        skipped = 0
        downloaded = 0
        errored = 0

        try:
            host = args.host
            if by_mac:
                host = find_by_mac(args.host, network)
                if host != address:
                    logger.info(f"Camera {args.host} is at {host}")
                    address = host
            base = "http://" + host
            url = f"{base}/blackvue_vod.cgi"

            logger.info(f"Getting {url}")
            result = requests.get(url, timeout=5)

            if result.status_code > 299:
                raise ValueError(f"{result.status_code} {result.reason}")

            content = result.content.splitlines()
            cam_files = []
            for f in content:
                if "Record" in f.decode():
                    video = f.decode().split(",")[0].split(":")[1]
                    cam_files.append(video)
                    if video.endswith("_NF.mp4"):
                        basename = video[:-5]
                        cam_files.append(basename + ".3gf")
                        cam_files.append(basename + ".gps")

            for f in sorted(cam_files):
                fn = f.split("/")[-1]
                y, m, d = fn[0:4], fn[4:6], fn[6:8]
                dest_dir = os.path.join(args.destination, y, m, d)
                if not os.path.isfile(os.path.join(dest_dir, fn)):
                    dest = os.path.join(args.destination, fn)
                    logger.info(f"Downloading {f} to {dest} ...")
                    try:
                        r = requests.get(base + f, stream=True, timeout=HTTP_TIMEOUT)
                        with open(dest + ".tmp", 'wb') as f:
                            shutil.copyfileobj(r.raw, f)
                        pathlib.Path(dest_dir).mkdir(parents=True, exist_ok=True)
                        os.rename(dest + ".tmp", os.path.join(dest_dir, fn))

                        downloaded += 1
                    except TimeoutError as rt:
                        logger.error(f"Connection timed out while downloading: {rt}")
                        errored += 1
                else:
                    logger.info(f"File {fn} already downloaded, skipping.")
                    skipped += 1

            logger.info(f"{len(cam_files)} total, {skipped} skipped, {downloaded} downloaded, {errored} errored.")

        except CameraNotFound as nf:
            logger.warning(nf)
            address = None
        except requests.exceptions.ReadTimeout as rt:
            logger.warning(f"Connection timeout to {args.host}: {rt}")
        except requests.exceptions.ConnectionError as ce:
            logger.warning(f"Cannot connect to {args.host}: {ce}")
        except ValueError as ve:
            logger.error(ve)
        except urllib3.exceptions.ReadTimeoutError as te:
            logger.error(te)

        logger.debug(f"Ending run, waiting {args.wait_time} seconds.")
        time.sleep(int(args.wait_time))
