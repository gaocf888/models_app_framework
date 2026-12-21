# vLLM 部署说明（Docker Compose）

本目录仅维护 **一种** 推荐部署方式：在 `docker/` 下使用 **Docker Compose** 构建镜像并运行服务。配置、启动脚本与模型通过 **卷挂载** 注入；镜像内仅包含基础环境、系统依赖与按构建参数选择的 Python 依赖。

## 适用场景

- **英伟达 GPU 服务器（LLM/VL）**：默认 `BASE_IMAGE` 为 `nvidia/cuda:12.3.0-runtime-ubuntu22.04`，`VLLM_REQUIREMENTS_PROFILE=full`，在镜像构建阶段通过 pip 安装 `vllm` 及配套依赖。
- **英伟达 GPU 服务器（Wan2.2 文生视频）**：使用独立平台 `nvidia-omni`（`Dockerfile-nvidia-omni` + vLLM-Omni），与上方 LLM 镜像分离；详见下文「Wan2.2 文生视频部署」。
- **国产算力 / 厂商软件栈**：将 `BASE_IMAGE` 指向厂商提供的已适配镜像（已含 vLLM、PyTorch 等），并设置 `VLLM_REQUIREMENTS_PROFILE=extras`，仅安装 `pyyaml` / `requests` / `psutil`，**避免**用 PyPI 覆盖厂商预装推理栈。

## 前置条件

- 已安装 **Docker** 与 **Docker Compose**（`docker compose` 或 `docker-compose`） [Kylin系统中，使用命令一键部署：bash <(wget -qO- https://xuanyuan.cloud/docker.sh)  ]。
- **英伟达环境**：宿主机安装 **NVIDIA 驱动** 与 **NVIDIA Container Toolkit**。
- **国产环境**：按厂商文档安装对应驱动与容器运行时；本仓库通过平台化 compose overlay 管理硬件差异。

基础镜像需允许在构建阶段执行包安装与 `pip`。**宿主机麒麟与容器底座 OS 无关**：英伟达常用 `Dockerfile-nvidia`（容器内 apt）；沐曦/寒武纪常用 `Dockerfile-mx`（Metax 等底座多为 Kylin/RHEL 系 → yum/dnf）；昇腾用 `Dockerfile-ascend`（官方 `vllm-ascend` 多为 Ubuntu 系 → apt）。由平台 overlay 自动选择 Dockerfile。

## 构建参数（`.env` 或 `docker compose build --build-arg`）

| 变量 | 含义 | 默认 |
|------|------|------|
| `BASE_IMAGE` | 构建阶段 `FROM` 的基础镜像 | `nvidia/cuda:12.3.0-runtime-ubuntu22.04` |
| `VLLM_REQUIREMENTS_PROFILE` | `full`：安装 `requirements.txt`（含 vLLM）；`extras`：仅 `requirements-extras.txt` | `full` |
| `VLLM_IMAGE` | 构建产出的镜像名 | `vllm-service:latest` |

在 `vllm-deploy/` 下复制并编辑环境变量：

```bash
cp .env.example .env
# 编辑 .env：国产场景示例
# BASE_IMAGE=your-registry/vendor-vllm:tag
# VLLM_REQUIREMENTS_PROFILE=extras
```

## 多平台 compose 结构（推荐）

为避免不同厂商显卡配置互相污染，仓库采用“基座 + 平台 overlay”：

- `docker/docker-compose.yml`：通用配置（`build.context`、端口、挂载、命令、健康检查）；**不含 `dockerfile`**，须与平台 overlay 合并使用。
- `docker/docker-compose.nvidia.yml`：英伟达 LLM/VL（`Dockerfile-nvidia`、`CUDA_VISIBLE_DEVICES`、GPU reservation）。
- `docker/docker-compose.nvidia-omni.yml`：英伟达 **vLLM-Omni** 文生视频（`Dockerfile-nvidia-omni`；独立镜像/容器；默认端口 **8001**、预设 `wan2.2-t2v-a14b-a100`）。与 LLM `vllm==0.17` 栈分离。
- `docker/docker-compose.cambricon.yml`：寒武纪（`Dockerfile-mx`、`privileged`、`MLU_VISIBLE_DEVICES`、`/dev` 透传）。
- `docker/docker-compose.mthreads.yml`：沐曦（`Dockerfile-mx`、Metax 默认 `BASE_IMAGE`、`privileged`、`MX_VISIBLE_DEVICES`、`/dev` 透传）。
- `docker/docker-compose.ascend.yml`：昇腾（`Dockerfile-ascend`、默认 `quay.io/ascend/vllm-ascend:v0.23.0-310p`、`runtime: ascend`、`ASCEND_RT_VISIBLE_DEVICES`、驱动卷）。910B 8 卡沿用同一 overlay，仅换 A2 镜像 `v0.23.0` 并取消注释 `[910B]` 项，见下文「昇腾 910B 8 卡部署」。

平台选择方式：

- 脚本方式：`./deploy.sh --platform nvidia|nvidia-omni|cambricon|mthreads|ascend`
- 环境变量方式：在 `.env` 设置 `VLLM_PLATFORM=nvidia|nvidia-omni|cambricon|mthreads|ascend` 后直接 `./deploy.sh`

若你有其他国产平台（例如燧原等），建议继续新增对应 `docker-compose.<platform>.yml`，不要把所有平台逻辑塞在一个文件里。

## 参数来源与覆盖逻辑（模型启动 / 部署）

> 参数配置优先级顺序：.env、config/models.yaml、config/vllm.yaml 
> 为避免调参时改错文件，建议按下面理解：

1. **模型推理参数主来源：`config/models.yaml` + `config/vllm.yaml`**
   - `models.yaml`：模型预设（`path`、`dtype`、`max_model_len`、`tensor_parallel_size`、多模态参数等）。
   - `vllm.yaml`：服务默认参数（`server/model/hardware/performance/multimodal`）。
   - 启动时 `start.py` 会先读取 `vllm.yaml`，再按 `MODEL_PRESET` 应用 `models.yaml` 预设。

2. **环境变量会覆盖部分 YAML 参数（运行期）**
   - `start.py` 中 `_apply_env_overrides` 会用环境变量覆盖配置：
   - `VLLM_HOST`、`VLLM_PORT`、`MODEL_PATH`、`SERVED_MODEL_NAME`、
     `TENSOR_PARALLEL_SIZE`、`GPU_MEMORY_UTILIZATION`、`MAX_MODEL_LEN`、`MAX_NUM_SEQS`。
   - 因此同一参数若在 YAML 与 `.env` 同时配置，最终以环境变量为准。

3. **容器部署参数不在 YAML 中**
   - 端口映射、卷挂载、健康检查、日志策略、`privileged`、设备透传等在 `docker-compose*.yml`。
   - 平台切换（`nvidia/cambricon/mthreads/ascend`）由 `deploy.sh --platform` 或 `.env` 的 `VLLM_PLATFORM` 决定。

4. **镜像构建参数是 build 阶段，不属于运行期 vLLM 参数**
   - `BASE_IMAGE`、`VLLM_REQUIREMENTS_PROFILE` 在 `Dockerfile` + compose `build.args` 生效。
   - 修改这类参数后需要重新构建镜像（`up --build`）。

5. **推荐调参顺序（实践）**
   - 先在 `models.yaml` 维护各模型“标准预设”；
   - 用 `vllm.yaml` 放通用默认；
   - 仅把环境差异（机器端口、路径、卡可见性、少量临时覆盖）放到 `.env`。

## 模型权重准备

默认离线路径约定：宿主机 `MODEL_PATH=/aidata/models/llm`，并通过 Compose 挂载到容器 `/workspace/models`。

```text
# 方式一：git-lfs
sudo yum install git-lfs   # 或 apt install git-lfs
git lfs install
mkdir -p /aidata/models/llm
cd /aidata/models/llm
git clone https://www.modelscope.cn/Qwen/Qwen2.5-VL-7B-Instruct.git
cd Qwen2.5-VL-7B-Instruct && git lfs pull
```

```text
# 方式二：ModelScope（国内常用）
pip install modelscope
python -c "from modelscope import snapshot_download; snapshot_download('qwen/Qwen2.5-VL-7B-Instruct', cache_dir='/aidata/models/llm/Qwen2.5-VL-7B-Instruct')"
```

```text
# 方式三：Hugging Face（可配合镜像站）
pip install huggingface-hub
python -c "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen2.5-VL-7B-Instruct', local_dir='/aidata/models/llm/Qwen2.5-VL-7B-Instruct', endpoint='https://hf-mirror.com')"
```

在 `config/vllm.yaml` / `config/models.yaml` 中确认模型路径与预设一致；若使用 `MODEL_PATH` 环境变量（默认 `/aidata/models/llm`）挂载自定义目录，请与配置中的路径对应。

## 构建与启动（完整步骤）

`.env` 建议放在 **`vllm-deploy/` 根目录**（与 `.env.example` 同级）。在 `docker/` 下执行 Compose 时，需显式指定 `--env-file ../.env`，否则 `${BASE_IMAGE}`、`VLLM_REQUIREMENTS_PROFILE` 等构建变量不会从根目录 `.env` 读取。

1. **准备配置与环境变量**
   - 在 `vllm-deploy/` 下复制环境变量模板并按需修改：
     > 针对使用的显卡和部署的模型，关键配置项：
     > BASE_IMAGE -- 基础镜像(国产卡使用厂商提供pytorch+vllm的开发框架镜像)
     > VLLM_REQUIREMENTS_PROFILE -- 安装依赖的版本(区分国产卡和N卡，国产卡基础镜像中已安装适配版pytorch和vllm，不需要再次安装)
     > VLLM_PLATFORM -- 针对使用deploy.sh脚本进行部署时选择 对应显卡的 docker-compose配置文件
     > MODEL_PRESET -- 配置的部署模型(据此从config/models.yaml中读取配置)
     > *_VISIBLE_DEVICES -- 指定容器中可见的加速卡编号
     > TENSOR_PARALLEL_SIZE -- 模型并行张量的卡数

     ```bash
     cd vllm-deploy
     cp .env.example .env
     vi .env
     ```

3. **选择平台（自动匹配 Dockerfile）**
   - `docker/` 下 Dockerfile：`Dockerfile-nvidia`（英伟达 LLM）、`Dockerfile-nvidia-omni`（英伟达 Wan/Omni）、`Dockerfile-mx`（沐曦·寒武纪 / yum）、`Dockerfile-ascend`（昇腾 / apt）。
   - **无需**再改 `docker-compose.yml`；通过 `deploy.sh --platform` 或手动 `-f docker-compose.<platform>.yml` 即可选中对应 `dockerfile` 与默认 `build.args`。
   - Wan2.2：`./deploy.sh --platform nvidia-omni`（依赖 `requirements-omni.txt`：`vllm==0.34.0` + `vllm-omni==0.34.0`；宿主机端口默认 **8001**）。
   - 国产场景在 `.env` 中设置 `BASE_IMAGE` 为厂商镜像，并保持 `VLLM_REQUIREMENTS_PROFILE=extras`（overlay 已默认为 `extras`，可被 `.env` 覆盖）。

4. **准备模型权重**
   - 按「模型权重准备」一节任意一种方式将模型下载到宿主机 `MODEL_PATH`（默认 `/aidata/models/llm`）下，并在 `config/vllm.yaml` / `config/models.yaml` 中确认路径与预设一致。

5. **构建并启动服务**
   - 推荐使用一键脚本（自动带上 `--env-file ../.env` 与平台 overlay）：

     ```bash
     cd vllm-deploy
     chmod +x deploy.sh
     ./deploy.sh --platform nvidia
     ```

   - 或手动执行（在 `docker/` 下）：

     ```bash
     cd vllm-deploy/docker
     docker compose --env-file ../.env -f docker-compose.yml -f docker-compose.nvidia.yml up -d --build
     # Wan/Omni（独立文件，勿与上面 LLM compose 混用同一容器）：
     # docker compose --env-file ../.env -f docker-compose.nvidia-omni.yml up -d --build
     # 沐曦：docker compose --env-file ../.env -f docker-compose.yml -f docker-compose.mthreads.yml up -d --build
     # 寒武纪：docker compose --env-file ../.env -f docker-compose.yml -f docker-compose.cambricon.yml up -d --build
     # 昇腾：docker compose --env-file ../.env -f docker-compose.yml -f docker-compose.ascend.yml up -d --build
     ```

6. **（可选）使用 docker 目录下的 .env**
   - 若将 `.env` 放在 `docker/.env`，可直接：

     ```bash
     cd vllm-deploy/docker
     docker compose up -d --build
     ```

   - 此时不再读取上一级 `.env`。

- **启动命令**在 `docker-compose.yml` 的 `command` 中：`python3 /workspace/scripts/start.py start`（脚本来自仓库挂载，非镜像内 COPY）。
- **健康检查**在 `docker-compose.yml` 的 `healthcheck` 中：执行挂载的 `scripts/health.py`。

查看日志：

```bash
cd docker
docker compose logs -f
```

停止：

```bash
docker compose down
```

## Wan2.2 文生视频部署（英伟达 vLLM-Omni，与 LLM 栈分离）

Wan2.2-T2V 属于**扩散文生视频**模型，必须使用 **vLLM-Omni**（入口 **`vllm-omni serve ... --omni`**，不是 plain `vllm`）。  
本仓库默认 LLM/VL 镜像（`Dockerfile-nvidia` + `requirements.txt` 中 `vllm==0.17.0`）**不能**启动 Wan；强行在 LLM 容器里传 `--omni` 会报 `unrecognized arguments`。

因此提供独立链路：

| 项 | LLM/VL（`nvidia`） | Wan 文生视频（`nvidia-omni`） |
|----|--------------------|------------------------------|
| Compose | `docker-compose.yml` + `docker-compose.nvidia.yml` | **仅** `docker-compose.nvidia-omni.yml` |
| Dockerfile | `Dockerfile-nvidia` | `Dockerfile-nvidia-omni` |
| 依赖 | `requirements.txt`（vllm 0.17） | `requirements-omni.txt`（vllm 0.34 + vllm-omni 0.34） |
| 容器名 | `vllm-service` | `vllm-service-omni` |
| 默认端口 | `8000` | **`8001`**（避免与现网 LLM 冲突） |
| 默认预设 | 如 `qwen2.5-vl-7b` | `wan2.2-t2v-a14b-a100`（2×A100 40G） |

两套可并存：LLM 继续占 8000，Wan 占 8001；**不要**把 Omni 依赖打进现网 LLM 镜像。

### 部署前准备

1. **权重**：放到宿主机 `MODEL_PATH`（默认 `/aidata/models/llm`）下，目录名与预设一致，例如：  
   `/aidata/models/llm/Wan2.2-T2V-A14B`  
   Compose 会挂载为容器内 `/workspace/models/...`，对应预设 `path: ./models/Wan2.2-T2V-A14B`。  
   官方 Omni 示例多为 **Diffusers** 布局；若加载失败，请确认目录是否为 Diffusers 格式（或换用 `*-Diffusers` 权重）。
2. **`.env` 建议**（`vllm-deploy/.env`）：

   ```bash
   VLLM_PLATFORM=nvidia-omni
   MODEL_PRESET=wan2.2-t2v-a14b-a100
   MODEL_PATH=/aidata/models/llm
   CUDA_VISIBLE_DEVICES=0,1          # 两张 A100
   TENSOR_PARALLEL_SIZE=1            # 本预设用 HSDP，勿设成 2（即便设了 start.py 也会压回 1）
   # VLLM_OMNI_PORT=8001             # 可选
   # BASE_IMAGE_OMNI=nvidia/cuda:12.6.0-runtime-ubuntu24.04
   ```

3. **硬件说明**：预设 `wan2.2-t2v-a14b-a100` 按 **2×NVIDIA A100 40GB** 编写（HSDP 切权重 + VAE tiling/slicing）。单卡 40G 通常不够 BF16 全载。

### 构建并启动（推荐手动命令）

在仓库的 `vllm-deploy/docker` 目录执行（会读取上一级 `.env`）：

```bash
cd docker
docker compose --env-file ../.env -f docker-compose.nvidia-omni.yml up -d --build
docker logs -f vllm-service-omni
```

说明：

- `--build`：首次或依赖变更时构建 `Dockerfile-nvidia-omni`（耗时较长，需能访问 PyPI/镜像源）。
- `-d`：后台运行；日志用上面的 `docker logs -f vllm-service-omni` 跟踪。
- 等价一键脚本：`cd vllm-deploy && ./deploy.sh --platform nvidia-omni`。

启动成功后，在日志中应能看到类似：

- `应用模型预设: wan2.2-t2v-a14b-a100`
- 启动命令形如：`vllm-omni serve ... --omni --use-hsdp --hsdp-shard-size 2 ...`（注意入口是 **`vllm-omni`**，不是 plain `vllm`）
- 服务就绪（健康检查通过）

若出现 `unrecognized arguments: --omni`，多半是：① 跑到了旧 LLM 镜像/容器；或 ② 用了 `vllm serve` 而非 `vllm-omni serve`。请确认 **`docker-compose.nvidia-omni.yml`**、容器名 **`vllm-service-omni`**，并同步最新 `scripts/start.py`。

构建阶段日志里若出现 `No module named 'vllm._C'` / `No CUDA runtime`，在 **无 GPU 的 build 机上属常见提示**；只要 `vllm-omni` 安装成功即可，真正加载 CUDA 扩展在容器运行时（`--gpus` / NVIDIA runtime）完成。

### 验证与停止

```bash
# 健康检查（宿主机端口默认 8001）
curl -s http://127.0.0.1:8001/health
curl -s http://127.0.0.1:8001/v1/models

# 停止 Omni 服务（在 docker/ 下）
docker compose -f docker-compose.nvidia-omni.yml down
```

文生视频 HTTP 协议与普通 `/v1/chat/completions` 不同，请按 vLLM-Omni / Wan 官方在线 serving 示例调用（如 `/v1/videos` 等）；此处健康检查仅确认进程与路由可用。

### 相关文件

- 预设：`config/models.yaml` → `wan2.2-t2v-a14b-a100`
- 依赖：`requirements-omni.txt`
- 镜像：`docker/Dockerfile-nvidia-omni`
- Compose：`docker/docker-compose.nvidia-omni.yml`

## 昇腾 910B 8 卡部署（可选；默认仍为 310P）

> 本节仅针对 **vllm-deploy** 在 **Atlas 800I A2 / 800T A2（8×910B，单卡 64GB HBM）** 上的部署，8 张卡**全部**分配给 vLLM。  
> 仓库内所有 910B 配置均为**注释状态**，默认生效的仍是 Atlas 300I Duo（310P）配置；切换时按下文逐项取消注释。

### 版本配套（整线配套，勿单独升级某一项）

| 层级 | 组件 | 910B（Atlas A2）版本 | 对照：当前 310P 默认 |
|------|------|----------------------|----------------------|
| 容器镜像 | vLLM-Ascend 底座 | `quay.io/ascend/vllm-ascend:v0.23.0`（Ubuntu 22.04）<br>可选 `v0.23.0-openeuler`、补丁版 `v0.23.0.post1` / `v0.23.0.post1-openeuler` | `v0.23.0-310p` |
| 容器镜像 | 镜像内软件 | vLLM 0.23.0 / CANN **9.1.0**（含 Toolkit + ops + NNAL）/ Python 3.12 / torch 2.10.0 / torch_npu 2.10.0.post4 / triton-ascend 3.2.2 / `SOC_VERSION=ascend910b1` | CANN 9.1.0（310P 专用包）/ Python 3.12 / 无 triton-ascend |
| 容器镜像 | 镜像基座 | `quay.io/ascend/cann:9.1.0-910b-ubuntu22.04-py3.12` | 310p 专用 CANN 基座 |
| 宿主机 | NPU 驱动 | `Ascend-hdk-910b-npu-driver_26.1.1_linux-aarch64.run`（鲲鹏机型）<br>`Ascend-hdk-910b-npu-driver_26.1.1_linux-x86-64.run`（x86 机型）<br>在线：`yum install -y Ascend910B-driver-26.1.1` / `apt-get install ascend910b-driver=26.1.1` | `Ascend-hdk-310p-npu-driver_26.1.1` |
| 宿主机 | NPU 固件 | `Ascend-hdk-910b-npu-firmware_9.0.0.9.220.run`（**文件名为固件号，不是 26.1.1**） | `Ascend-hdk-310p-npu-firmware_9.0.0.9.220.run` |
| 宿主机 | Ascend Docker Runtime | `Ascend-docker-runtime_26.1.0_linux-<aarch64\|x86_64>.run`（MindCluster 26.1.0；补丁 26.1.1 亦兼容 HDK 26.1.X） | 同 26.1.0 |

配套依据与兼容范围：

- **CANN 9.1.0 与 HDK**：CANN 9.1.0 发行说明的标准配套为 HDK **26.0.RC1**，兼容 HDK **25.2.X / 25.3.X / 25.5.X / 26.0.RC1**（25.0.X 不兼容）；CANN 9.1.X 安装指南中 Atlas A2 在线安装的驱动版本为 **26.1.1**。本仓库与 310P 现场保持同一代 **HDK 26.1.1 + 固件 9.0.0.9.220**，便于统一运维。
- **Runtime 与 HDK**：MindCluster（含 Ascend Docker Runtime）26.1.0 / 26.1.1 兼容 HDK 25.5.X / 26.0.X / 26.1.X、CANN 8.5.X～9.1.X。
- **芯片包名必须为 `910b`**：不要下载 `310p`、`910`（Atlas 训练系列旧卡）、`a3` 的包；架构按服务器 CPU 选 `aarch64` 或 `x86-64`。
- 驱动/固件下载：[昇腾社区固件与驱动](https://www.hiascend.com/hardware/firmware-drivers)（产品选 Atlas 800I A2 / 800T A2，CANN 9.1.0，HDK 26.1.1）；OBS 路径同 310P：`https://ascend-repo.obs.cn-east-2.myhuaweicloud.com/Ascend%20HDK/Ascend%20HDK%2026.1.1/`（需带 `Referer: https://www.hiascend.com/`）。
- 版本核对入口：[昇腾版本配套查询助手](https://www.hiascend.com/developer/download/compatibility)、[vLLM-Ascend 安装文档 v0.23.0](https://docs.vllm.ai/projects/ascend/en/v0.23.0/installation.html)。

### 宿主机安装顺序

```bash
# 首次安装：驱动 → 固件；覆盖升级：固件 → 驱动（均为 root）
./Ascend-hdk-910b-npu-driver_26.1.1_linux-aarch64.run --full --install-for-all
./Ascend-hdk-910b-npu-firmware_9.0.0.9.220.run --full
reboot
npu-smi info                          # 应看到 8 个 910B（910B1/B2/B3 为 64GB；910B4 为 32GB，不适用本节参数）
cat /usr/local/Ascend/driver/version.info   # Version=26.1.1

./Ascend-docker-runtime_26.1.0_linux-aarch64.run --install
systemctl daemon-reload && systemctl restart docker
docker info --format 'default={{.DefaultRuntime}}'   # 期望 default=ascend
```

### 切换步骤（取消注释即可，无需改代码）

| 文件 | 操作 |
|------|------|
| `.env`（由 `.env.example` 复制） | 注释掉 310P 块的 `BASE_IMAGE` / `ASCEND_RT_VISIBLE_DEVICES` / `TENSOR_PARALLEL_SIZE`；取消注释「昇腾 910B 8 卡」块；`MODEL_PRESET=qwen3.6-27b-910b` |
| `docker/docker-compose.ascend.yml` | 取消注释带 `[910B]` 标记的 `shm_size`、`PYTORCH_NPU_ALLOC_CONF` / `HCCL_BUFFSIZE` / `OMP_PROC_BIND`、`/usr/local/dcmi` 与 `/etc/ascend_install.info` 挂载 |
| `docker/Dockerfile-ascend` | 无需修改（`BASE_IMAGE` 由 `.env` 传入）；构建逻辑对 A2 镜像通用 |
| `config/models.yaml` | 取消注释 `qwen3.6-27b-910b` 预设 |

关键参数（`qwen3.6-27b-910b`，按单卡 64GB）：

- **TP=2 × DP=4 = 8 卡**：BF16 权重约 54GB，TP=2 时每卡约 27GB 权重，余量给 KV Cache；其余卡做数据并行提升吞吐（vLLM-Ascend 官方「DP 优先」建议）。DP 通过预设 `extra_args` 传入 `--data-parallel-size 4`。
- `.env` 中 `TENSOR_PARALLEL_SIZE` 会覆盖预设，**必须为 2**；`TP × DP` 必须等于可见卡数 8。
- `dtype=bfloat16`、`FULL_DECODE_ONLY` 图模式、`max_model_len=131072`、`max_num_seqs=32`（每个 DP 组）、关 prefix caching。
- `served_model_name` 仍为 `qwen3.6-27b`，上层应用无需改配置。

```bash
cd vllm-deploy
./deploy.sh --platform ascend
docker logs -f vllm-service          # 期望启动命令含 --tensor-parallel-size 2 --data-parallel-size 4 --dtype bfloat16
npu-smi info                         # 8 张卡均有 HBM 占用
curl -s http://127.0.0.1:8000/v1/models
```

回退 310P：恢复 `.env` 中 310P 块与原 `MODEL_PRESET`，重新注释 910B 项后 `./deploy.sh --platform ascend`。

## 监控（已废弃内嵌 profile）

> **Deprecated**：本目录 `docker compose --profile monitoring` 仅抓取 vLLM，且与全栈监控职责冲突。  
> **请改用** 仓库根目录 [`monitoring-deploy/`](../monitoring-deploy/README.md)（Prometheus + Grafana + Alertmanager + Blackbox）。  
> 方案说明：[`docs/系统Prometheus资源监控实现方案.md`](../docs/系统Prometheus资源监控实现方案.md)。

过渡期若仍使用旧 profile：

```bash
cd docker
docker compose --profile monitoring up -d
```

Prometheus 监听 `9090`，配置见 `docker/prometheus.yml`（**仅** vLLM）。

## 部署后快速验证

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/v1/models
curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen2.5-vl-7b-instruct",
    "messages": [{"role": "user", "content": "你好，做个自我介绍"}],
    "max_tokens": 64,
    "temperature": 0.2
  }'
```

若 `served_model_name` 不是 `default`，请将请求中的 `model` 改为实际名称。

## 切换模型（改环境变量后重建容器）

在 `vllm-deploy/.env` 中修改 `MODEL_PRESET`、设备可见变量（英伟达用 `CUDA_VISIBLE_DEVICES`，寒武纪用 `MLU_VISIBLE_DEVICES`，其他国产用对应厂商变量）、`TENSOR_PARALLEL_SIZE` 等，然后：

```bash
cd vllm-deploy
./deploy.sh --platform nvidia
```

## LangChain 调用示例

```python
from langchain_openai import ChatOpenAI
import yaml
from pathlib import Path

config_path = Path("config/vllm.yaml")  # 宿主机上 vllm-deploy 目录
with open(config_path) as f:
    config = yaml.safe_load(f)

llm = ChatOpenAI(
    model=config["server"].get("served_model_name", "default"),
    openai_api_key="EMPTY",
    base_url=f"http://{config['server']['host']}:{config['server']['port']}/v1",
    temperature=0.7,
    max_tokens=512,
)
print(llm.invoke("你好，请介绍一下自己").content)
```

## 硬件与性能调优（摘录）

在 `config/vllm.yaml` 中按显存与并发调整，例如：

```yaml
# Qwen2.5-VL-7B（单卡 24GB 量级）
hardware:
  tensor_parallel_size: 1
  gpu_memory_utilization: 0.8

# 高并发
performance:
  max_num_seqs: 64
  max_num_batched_tokens: 65536
  enable_prefix_caching: true
```

更多预设见 `config/models.yaml`。
