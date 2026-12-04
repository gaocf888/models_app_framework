# -*- coding: utf-8 -*-
"""生成《安装部署手册》Word文档（格式对齐实施方案）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from _doc_style import META, DocBuilder  # noqa: E402

OUT = Path(__file__).resolve().parent / (
    "北京市地面沉降监测系统运行（2026年）—基于AI大模型的地面沉降数据智能分析与运维能力提升项目安装部署手册.docx"
)


def cover(b: DocBuilder) -> None:
    b.blank(3)
    for line in [
        "北京市地面沉降监测系统运行（2026年）",
        "基于AI大模型的地面沉降数据智能分析",
        "与运维能力提升项目",
        "安装部署手册",
    ]:
        b.center_line(line, size=22)
    b.blank(6)
    b.center_line(META["party_b"], size=18)
    b.center_line("2026年12月", size=18)
    b.pb()


def build() -> Path:
    b = DocBuilder()
    cover(b)
    b.toc(
        [
            "第一章 概述",
            "1.1.编写目的与读者",
            "1.2.部署原则与边界",
            "1.3.文档约定",
            "第二章 部署架构与组件",
            "2.1.总体架构",
            "2.2.组件清单与依赖顺序",
            "2.3.网络与安全边界",
            "第三章 环境准备",
            "3.1.硬件与操作系统",
            "3.2.基础软件与容器环境",
            "3.3.模型与目录准备",
            "3.4.跨区业务库连通准备",
            "第四章 分步安装部署",
            "4.1.部署前检查清单",
            "4.2.部署向量检索（EasySearch）",
            "4.3.部署大模型推理（vLLM）",
            "4.4.部署嵌入/重排服务（MIS-TEI，昇腾推荐）",
            "4.5.部署应用服务栈",
            "4.6.门户与统一入口",
            "第五章 关键配置说明",
            "5.1.配置文件位置",
            "5.2.大模型与检索配置",
            "5.3.地降业务域与NL2SQL配置",
            "5.4.Service API Key接口鉴权",
            "5.5.会话、日志与端口",
            "第六章 启动验证与验收抽测",
            "6.1.健康检查",
            "6.2.功能联调验证",
            "6.3.指标与安全抽测要点",
            "第七章 日常运维",
            "7.1.常用运维命令",
            "7.2.备份与回滚",
            "7.3.监控与应急",
            "第八章 故障排查",
            "附录 配置与检查表",
        ]
    )

    # ===== 第一章 =====
    b.h1("第一章概述")
    b.h2("1.1.编写目的与读者")
    b.body(
        "本手册用于指导本项目在政务云环境下的安装、配置、启动验证与日常运维，"
        "面向实施工程师、运维人员及验收技术人员。手册内容与现网“应用与推理一体化节点”部署方式一致，"
        "强调容器化分栈、最小数据暴露与安全内建。"
    )
    b.h2("1.2.部署原则与边界")
    b.bullet("单机/单节点容器化分层部署：应用、缓存、对象存储、向量检索、模型推理分栈组网。")
    b.bullet("业务监测库不整库镜像至AI服务器；按查询任务远程只读拉取并最小缓存。")
    b.bullet("大模型、知识库与应用服务统一部署于政务云政务外网区，严禁公网端口映射与暴露。")
    b.bullet("跨区访问按源/目的IP、端口白名单最小开放；业务库使用只读账号。")
    b.h2("1.3.文档约定")
    b.body(
        "文中命令以Linux Bash为例；路径以仓库根目录为相对起点。"
        "敏感信息（数据库密码、Service API Key等）一律使用占位符，实际值由运维在环境变量或密钥系统中注入，禁止写入版本库。"
        "本项目地降业务域配置包名称为subsidence。"
    )
    b.pb()

    # ===== 第二章 =====
    b.h1("第二章部署架构与组件")
    b.h2("2.1.总体架构")
    b.body(
        "系统按「交互—服务—数据—算力」四层构建。"
        "模型推理、知识检索与应用服务部署于政务外网区；地面沉降监测业务库位于六里桥侧，"
        "经互通策略区以IP/端口白名单受控只读访问。"
    )
    b.fig("架构图_AI地面沉降智能分析与运维系统.png", "系统总体架构图", width=6.2)
    b.fig("plan_img_14.png", "部署网络与安全边界示意图", width=6.2)

    b.h2("2.2.组件清单与依赖顺序")
    b.table(
        ["组件", "目录/形态", "作用"],
        [
            ["大模型推理", "vllm-deploy/", "OpenAI兼容推理接口"],
            ["向量+全文检索", "rag_db-deploy/（EasySearch）", "知识库索引与检索"],
            ["嵌入/重排", "mis-tei-deploy/（昇腾推荐）", "向量化与重排序"],
            ["应用API", "app/app-deploy/", "问答/NL2SQL/报告/知识等编排"],
            ["会话缓存", "应用栈内Redis", "多轮会话热数据"],
            ["扫描解析（可选）", "mineru-deploy/", "扫描件PDF解析"],
            ["业务库（远程）", "六里桥侧PostgreSQL", "只读查数，不本地整库"],
            ["可视化门户", "前端统一入口", "用户操作界面"],
        ],
        "主要部署组件",
    )
    b.body("推荐启动顺序：EasySearch → vLLM →（可选）MIS-TEI/MinerU → 应用栈 → 门户联调 → 业务库连通验证。")

    b.h2("2.3.网络与安全边界")
    b.body(
        "部署上区分三类边界：用户访问边界（门户登录与角色权限）、服务调用边界（Service API Key鉴权）、"
        "数据访问边界（SQL安全网关+跨区白名单+只读账号）。"
        "容器之间通过Docker网络互联，勿将vLLM、EasySearch管理端口对非授权网络开放。"
    )
    b.table(
        ["边界", "控制措施"],
        [
            ["用户访问", "门户统一登录、角色授权"],
            ["服务调用", "Authorization: Bearer <Service API Key>"],
            ["数据访问", "只读账号、表/JOIN白名单、语句校验、行数/超时限制"],
            ["跨区互通", "源/目的IP端口白名单、最小开放、无公网映射"],
            ["审计", "请求日志、分析过程留痕、敏感字段脱敏"],
        ],
        "安全边界控制要点",
    )
    b.pb()

    # ===== 第三章 =====
    b.h1("第三章环境准备")
    b.h2("3.1.硬件与操作系统")
    b.body(
        "本项目采用单台专用服务器作为应用与推理一体化节点，不承担生产业务库主库职责，"
        "也不建议作为大模型全量预训练平台。操作系统采用国产麒麟等安全可控版本；"
        "推理侧按现网配置使用Atlas 300I/昇腾NPU资源。"
    )
    b.table(
        ["类别", "要求/建议"],
        [
            ["操作系统", "麒麟等国产OS（与现网一致）"],
            ["容器", "Docker Engine + Docker Compose插件"],
            ["算力", "昇腾NPU（大模型推理；嵌入/重排可用MIS-TEI独立服务）"],
            ["磁盘", "预留模型权重、知识索引、日志与报告成果空间"],
            ["网络", "政务外网可达；至业务库按白名单互通"],
        ],
        "环境基线要求",
    )

    b.h2("3.2.基础软件与容器环境")
    b.numbered("安装并启用Docker与Compose，确认当前用户具备容器管理权限。")
    b.numbered("核对系统时间、DNS与代理策略，确保镜像与依赖可按单位规范获取（离线环境需预置镜像）。")
    b.numbered("创建部署所需Docker网络（如vLLM网络、RAG网络、应用内部网络等），名称与compose配置保持一致。")
    b.code_block(
        """docker version
docker compose version
docker network ls"""
    )

    b.h2("3.3.模型与目录准备")
    b.body(
        "请按现网方案准备大模型权重、嵌入模型与重排模型目录，并在compose中以只读方式挂载。"
        "离线环境须提前将完整模型目录同步至宿主机约定路径（如/aidata/models/...），避免运行时访问外网下载。"
    )
    b.bullet("大模型：与vllm-deploy配置中的served_model_name一致。")
    b.bullet("嵌入/重排：昇腾现场推荐由mis-tei-deploy提供HTTP服务；或按文档挂载本地模型目录。")
    b.bullet("更换嵌入模型导致向量维度变化时，须递增索引版本并全量重新摄入知识。")

    b.h2("3.4.跨区业务库连通准备")
    b.numbered("向网络管理员申请AI区访问业务库的源IP、目的IP、端口白名单。")
    b.numbered("在业务库侧创建只读账号，授权所需schema/表的SELECT权限。")
    b.numbered("在应用侧配置地降业务域（subsidence）连接信息与表范围/JOIN白名单。")
    b.numbered("使用只读账号从AI节点试连，确认可查询样例表且无法执行写操作。")
    b.pb()

    # ===== 第四章 =====
    b.h1("第四章分步安装部署")
    b.h2("4.1.部署前检查清单")
    b.table(
        ["检查项", "标准"],
        [
            ["OS/驱动/NPU", "节点可识别NPU，驱动与运行时正常"],
            ["Docker", "可拉取/加载镜像并启动容器"],
            ["模型目录", "权重完整、权限可读、路径与compose一致"],
            ["网络策略", "跨区白名单已生效"],
            ["密钥材料", "Service API Key、库密码已准备且未入库"],
            ["磁盘空间", "满足模型+索引+日志预留"],
        ],
        "部署前检查清单",
    )

    b.h2("4.2.部署向量检索（EasySearch）")
    b.body("进入rag_db-deploy目录，复制环境文件并启动EasySearch栈。账号密码须与后续应用侧RAG_ES_*配置一致。")
    b.code_block(
        """cd rag_db-deploy
cp .env.example .env
# 编辑 .env：管理员密码、端口、数据目录等
docker compose -f docker-compose.easysearch_bak0.yml --env-file .env up -d
# 检查容器健康与9200端口可达（以实际compose为准）"""
    )

    b.h2("4.3.部署大模型推理（vLLM）")
    b.body(
        "进入vllm-deploy，按卡型选择平台参数启动。"
        "地降现网以昇腾为例，启动后确认OpenAI兼容接口可访问，模型名与应用LLM_DEFAULT_MODEL一致。"
    )
    b.code_block(
        """cd vllm-deploy
cp .env.example .env
chmod +x deploy.sh
# 昇腾示例：
./deploy.sh --platform ascend
# 英伟达示例：./deploy.sh --platform nvidia"""
    )

    b.h2("4.4.部署嵌入/重排服务（MIS-TEI，昇腾推荐）")
    b.body(
        "昇腾现场推荐独立部署mis-tei-deploy，应用侧通过HTTP调用嵌入与重排，避免应用容器占用NPU。"
        "启动后记录服务地址，写入应用.env中的MIS_TEI_*与BACKEND配置。"
    )
    b.code_block(
        """cd mis-tei-deploy
cp .env.example .env
docker compose --env-file .env up -d"""
    )

    b.h2("4.5.部署应用服务栈")
    b.body(
        "应用栈位于app/app-deploy。首次复制.env.example为.env并完成地降业务配置后启动。"
        "昇腾推荐：在MIS-TEI已就绪前提下，使用默认docker-compose.yml启动（嵌入/重排走mis_tei）。"
    )
    b.code_block(
        """cd app/app-deploy
cp .env.example .env
# 编辑 .env：见第五章（LLM/RAG/业务域/API Key/端口等）
docker network create paddle-layout-stack 2>/dev/null || true
docker compose --env-file .env -f docker-compose.yml up -d --build
# 查看状态
docker compose ps
docker logs -f models-app --tail 200"""
    )
    b.body(
        "若使用英伟达/沐曦等其他算力形态，请改用对应子目录compose（docker-nvidia/、docker-mx/等），"
        "并设置EMBEDDING_DEVICE/RAG_RERANKER_DEVICE等参数，细节以app/app-deploy/README.md为准。"
    )

    b.h2("4.6.门户与统一入口")
    b.body(
        f"可视化门户作为用户统一入口，需与应用API地址、鉴权方式正确对接。"
        f"现网演示地址为{META['url']}。"
        f"部署完成后应使用授权账号登录门户“{META['portal']}”，"
        "验证左侧导航中智能问答、生成报告、知识库管理、数据查询与系统管理（含菜单/用户/角色）可达。"
    )
    b.fig("01_login.png", "门户登录页（部署后验证）", width=5.6)
    b.fig("02_home.png", "登录后主界面（部署后验证）", width=5.6)
    b.pb()

    # ===== 第五章 =====
    b.h1("第五章关键配置说明")
    b.h2("5.1.配置文件位置")
    b.table(
        ["配置", "位置", "说明"],
        [
            ["应用环境变量", "app/app-deploy/.env", "主配置，勿提交真实密钥"],
            ["示例模板", "app/app-deploy/.env.example", "字段说明与默认值"],
            ["地降NL2SQL配置包", "configs/nl2sql_business/subsidence/", "表范围、JOIN白名单、语义等"],
            ["地降问答配置包", "configs/chatbot_business/subsidence/", "意图/提示词等业务配置"],
            ["提示词", "configs/prompts.yaml等", "问答/查数/报告提示词"],
        ],
        "关键配置位置",
    )

    b.h2("5.2.大模型与检索配置")
    b.body("至少确认以下变量（示例为占位，按现网填写）：")
    b.code_block(
        """LLM_DEFAULT_MODEL=<与vLLM served_model_name一致>
LLM_DEFAULT_ENDPOINT=http://vllm-service:8000/v1
LLM_DEFAULT_API_KEY=<如vLLM启用鉴权则填写>

RAG_VECTOR_STORE_TYPE=es
RAG_ES_HOSTS=https://rag-easysearch:9200
RAG_ES_USERNAME=admin
RAG_ES_PASSWORD=<与EasySearch一致>
RAG_ES_VERIFY_CERTS=false

EMBEDDING_BACKEND=mis_tei
RAG_RERANKER_BACKEND=mis_tei
MIS_TEI_EMBED_BASE_URL=http://mis-tei-embed:8080
MIS_TEI_RERANK_BASE_URL=http://mis-tei-rerank:8080"""
    )

    b.h2("5.3.地降业务域与NL2SQL配置")
    b.body(
        "地降部署须切换业务域为subsidence，并配置业务库只读连接。"
        "表范围与JOIN白名单以配置包文件为准；库结构变更后须同步更新白名单并补充NL2SQL相关知识摄入。"
    )
    b.code_block(
        """CHATBOT_DOMAIN=subsidence
CHATBOT_PROMPT_DEFAULT_VERSION=subsidence_v1
CHATBOT_NL2SQL_ROUTE_ENABLED=true
NL2SQL_BUSINESS_DOMAIN=subsidence
DB_PASSWORD=<业务库只读账号密码>
# 按需：
# SUBSIDENCE_DATA_SOURCE=realtime
# SUBSIDENCE_SCHEMA_REALTIME=public
# OM_RESULT_SCHEMA=om_result"""
    )
    b.bullet("准实时与人工校准数据源路由互斥，避免同句混用口径。")
    b.bullet("运维类表（om_result）按现网规则过滤最新快照批次。")
    b.bullet("建议同步摄入nl2sql_schema、nl2sql_biz_knowledge、nl2sql_qa_examples等知识命名空间。")

    b.h2("5.4.Service API Key接口鉴权")
    b.body(
        "业务HTTP接口（如/chatbot、/nl2sql、/analysis、/rag、/llm、/ops等）须携带："
        "Authorization: Bearer <Service API Key>。"
        "密钥由运维离线生成并写入SERVICE_API_KEYS（支持多钥轮换），应用不提供在线发钥接口。"
    )
    b.code_block(
        """SERVICE_API_KEYS=<key1>,<key2>
# 生成示例（在仓库根目录）：
# PYTHONPATH=. python -c "from app.auth.keygen import generate_service_api_key; print(generate_service_api_key())" """
    )
    b.body("健康检查与metrics等探活接口可不鉴权；OpenAPI文档入口可另设Basic认证保护。")

    b.h2("5.5.会话、日志与端口")
    b.code_block(
        """REDIS_URL=redis://redis:6379/0
CONV_SESSION_TTL_MINUTES=60
APP_PORT=8083
LOG_FILE_ENABLED=true
LOG_FILE=/workspace/logs/app.log"""
    )
    b.body(
        "APP_PORT为应用映射到宿主机的端口；门户反代或网关应指向该服务。"
        "日志建议开启文件轮转并落盘到宿主机logs目录，便于审计与排障。"
    )
    b.pb()

    # ===== 第六章 =====
    b.h1("第六章启动验证与验收抽测")
    b.h2("6.1.健康检查")
    b.numbered("检查各容器状态为healthy/running。")
    b.numbered("访问应用健康检查接口（如/health或/api/health），确认返回正常。")
    b.numbered("分别探活vLLM与EasySearch、MIS-TEI接口。")
    b.numbered("使用合法Service API Key调用受保护接口，确认401/503策略符合预期（缺钥/错钥拒绝）。")

    b.h2("6.2.功能联调验证")
    b.table(
        ["验证项", "操作", "期望"],
        [
            ["门户登录", "授权账号登录", "进入系统且菜单符合角色"],
            ["通用问答", "提一般性问题", "数秒内有效回答"],
            ["专业RAG问答", "提规范类问题", "含引用且相关"],
            ["NL2SQL查数", "自然语言取数", "返回正确表/说明"],
            ["报告生成", "选模板生成", "可预览导出"],
            ["知识库", "检索/预览", "文档可见可打开"],
        ],
        "功能联调验证表",
    )
    b.fig("05_query.png", "数据查询联调示意", width=5.6)
    b.fig("06_report.png", "报告生成联调示意", width=5.6)

    b.h2("6.3.指标与安全抽测要点")
    b.bullet("并发：不少于5人同时访问，服务稳定。")
    b.bullet("时延：向量检索、问答、查数、报告生成达到约定目标（详见成果报告指标表）。")
    b.bullet("安全负向：危险SQL/越权问法应被拦截并审计。")
    b.bullet("版本冻结：验收前冻结模型、提示词、语义层、报告模板、SQL白名单与网络策略。")
    b.pb()

    # ===== 第七章 =====
    b.h1("第七章日常运维")
    b.h2("7.1.常用运维命令")
    b.code_block(
        """cd app/app-deploy
docker compose ps
docker compose logs -f --tail=200 models-app
docker compose restart models-app
# 更新宿主机挂载的app/configs后，通常restart即可；依赖变更需rebuild"""
    )
    b.h2("7.2.备份与回滚")
    b.bullet("备份对象：.env（脱敏副本）、compose文件、知识索引数据目录、报告成果、关键配置包与prompts。")
    b.bullet("模型与提示词、SQL白名单、网络策略变更前保留可回滚版本号与回滚包。")
    b.bullet("回滚步骤：停服 → 恢复配置/镜像/数据目录 → 启动 → 健康检查与核心用例回归。")

    b.h2("7.3.监控与应急")
    b.body(
        "建议监控服务器资源、NPU/模型在线率、应用接口成功率与时延、跨区连通性、知识入库与报告任务成功率。"
        "典型应急场景包括：跨区中断、模型异常、向量库故障、异常SQL拦截激增、磁盘告警、鉴权失败激增。"
        "发生异常应先阻断风险、保留证据，再按预案恢复并复核白名单与只读账号。"
    )
    b.pb()

    # ===== 第八章 =====
    b.h1("第八章故障排查")
    b.table(
        ["现象", "排查方向", "处理建议"],
        [
            ["应用503且提示API Key未配置", "SERVICE_API_KEYS为空", "注入密钥并重启应用"],
            ["接口401", "Bearer错误或未携带", "核对调用方密钥与轮换状态"],
            ["无法连业务库", "白名单/账号/路由", "核查跨区策略与只读账号、DB配置"],
            ["查数被拦截", "表不在白名单或非SELECT", "更新table_scope/join白名单；纠正问法"],
            ["问答无检索结果", "EasySearch或索引为空", "检查RAG_ES_*；确认已摄入知识"],
            ["回答缓慢", "vLLM未就绪/冷启动", "检查推理容器；预热探活"],
            ["嵌入/重排失败", "MIS-TEI或模型路径", "检查mis-tei服务与BACKEND配置"],
            ["门户能开但功能失败", "网关地址或鉴权对接", "核对门户到API的基址与密钥头"],
        ],
        "常见故障排查",
    )
    b.pb()

    # ===== 附录 =====
    b.h1("附录配置与检查表")
    b.h2("A.上线检查表（摘要）")
    b.table(
        ["序号", "检查内容", "结果（是/否）"],
        [
            ["1", "容器全部运行正常"],
            ["2", "健康检查通过"],
            ["3", "门户登录与角色正确"],
            ["4", "问答/查数/报告三类能力可用"],
            ["5", "跨区只读查数成功"],
            ["6", "危险SQL拦截有效"],
            ["7", "日志与审计可查询"],
            ["8", "备份与回滚路径明确"],
            ["9", "无公网映射"],
            ["10", "版本冻结清单已签字确认"],
        ],
        "上线检查表",
    )
    b.h2("B.相关文档索引")
    b.bullet("app/app-deploy/README-simple-deploy.md：上线执行主线")
    b.bullet("app/app-deploy/README.md：完整部署与多算力形态说明")
    b.bullet("docs/Service-API-Key-认证与安全说明.md：接口鉴权说明")
    b.bullet("成果报告：指标、安全与验收测试记录")
    b.body(
        f"本手册由{META['party_b']}编制，配合现网环境使用。"
        f"门户验证地址：{META['url']}。"
    )

    return b.save(OUT)


if __name__ == "__main__":
    p = build()
    print("wrote", p)
