# blackvue-download
Download video files from BlackVue camera

## How to use
Run the python script and pass it two arguments: the destination directory and the IP/hostname of the camera. The camera will need to be cloud connected for the script to work.

It will run continuously and will wait 5 minutes between trying to reach the host.

```bash
python ./blackvue-download.py /home/me/BlackVue 192.168.0.123 
```

### By MAC address

The camera can be given by its MAC address instead, so it is found whatever IP address it has:

```bash
python ./blackvue-download.py /home/me/BlackVue 00:25:42:12:34:56
```

Before each run the script looks the MAC address up in the kernel's neighbour (ARP) table, first asking every address on the directly connected networks of up to 256 addresses. This needs Linux, and the script has to be on the same network segment as the camera. Use `--network` (or the `NETWORK` environment variable) to look on one network only, e.g. `--network 192.168.0.0/24`.

The script will place the files in subfolders based on year, month, and day (YYYY/MM/DD). It will not copy files that it has already copied.

You may need to install the requirements first:

```bash
pip install -r requirements.txt
```

## Docker

There is a Docker image available. Simply map a volume where you want it stored and pass the hostname/IP of the camera:

`docker run -v /home/me/BlackVue:/data philrw/blackvue-download 192.168.0.123`

To find the camera by MAC address the container has to share the host's network:

`docker run --network host -v /home/me/BlackVue:/data philrw/blackvue-download 00:25:42:12:34:56`

If you don't map the [data volume](https://docs.docker.com/storage/), it will be anonymous.
