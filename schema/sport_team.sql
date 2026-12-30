-- ============================================================
-- 运动组队系统 · 建表 SQL + 演示数据
-- 数据库：MySQL 8.0
-- 依据：运动组队系统_E-R图转表版.pptx（最终设计，4 张表）
-- 已落实：时间戳（报名默认当前时间）+ 冲突检测（同时间同地点触发器）
-- 用法：用 Navicat / MySQL Workbench 新建数据库 sport_team，然后整段执行本文件
--
-- ------------------------------------------------------------
-- 相对组长原稿（schema/sport_team.original.sql）的修改，共 7 处：
--   ① 冲突判定改为「规范化后的地点」比较：TRIM + 去半角空格 + 去全角空格
--      → 修掉「体育馆篮球场」与「体育馆 篮球场」被当成两个地点、可绕过约束的漏洞
--   ② UPDATE 触发器只在「地点/开始/结束/状态」变化时才做冲突检测
--      → 修掉「改个标题也被判冲突」的误报；并允许对已取消的组队做普通字段修改
--   ③ team_apply 的两个外键加 ON DELETE CASCADE
--      → 参照完整性由数据库保证，应用层不再手工先删子表
--   ④ 补 4 个索引：冲突检测查找、列表筛选排序、报名时间排序、发起人筛选
--   ⑤ 报名截止时间、需求人数的注释写清语义（需求人数**不含**发起人）
--   ⑥ 每个字段补 COMMENT 说明，供《数据字典》直接取用
--   ⑦ team_info 新增 创建时间 字段（发布时间戳），列表页要显示"什么时候发的"
-- 表数、字段类型与原稿一致，只在 team_info 里多了一个 创建时间 字段（其余未增删）。
-- ============================================================

CREATE DATABASE IF NOT EXISTS sport_team DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE sport_team;

-- ------------------------------------------------------------
-- 1. 用户表（sys_user）
-- ------------------------------------------------------------
CREATE TABLE sys_user (
    用户ID     INT PRIMARY KEY AUTO_INCREMENT COMMENT '主键，用户唯一编号',
    用户名     VARCHAR(50)  NOT NULL UNIQUE COMMENT '登录用户名，注册后不可改',
    密码哈希   VARCHAR(64)  NOT NULL COMMENT 'PBKDF2-HMAC-SHA256 派生值（十六进制），不存明文；兼容旧版 SHA-256 值',
    盐值       VARCHAR(32)  NOT NULL COMMENT '注册时随机生成的盐值（16 位十六进制）',
    真实姓名   VARCHAR(50)  COMMENT '真实姓名，选填；为空时界面显示用户名',
    性别       ENUM('男','女','保密') DEFAULT '保密' COMMENT '性别',
    手机号     VARCHAR(20)  COMMENT '手机号，选填',
    邮箱       VARCHAR(100) COMMENT '邮箱，选填',
    头像       VARCHAR(255) COMMENT '头像图片路径（预留，未使用）',
    角色       ENUM('普通用户','管理员') DEFAULT '普通用户' COMMENT '权限区分；管理员为预留角色，暂无管理界面',
    账号状态   ENUM('正常','封禁') DEFAULT '正常' COMMENT '封禁后不能登录，已登录的会话也会被清除',
    注册时间   DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '时间戳：注册时间，由数据库生成',
    INDEX idx_user_status (账号状态)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

-- ------------------------------------------------------------
-- 2. 运动项目表（sport_type）
-- ------------------------------------------------------------
CREATE TABLE sport_type (
    项目ID     INT PRIMARY KEY AUTO_INCREMENT COMMENT '主键，运动项目唯一编号',
    运动名称   VARCHAR(50) NOT NULL UNIQUE COMMENT '如篮球、羽毛球、跑步',
    项目简介   VARCHAR(200) COMMENT '项目简介',
    启用状态   TINYINT DEFAULT 1 COMMENT '1=启用 0=停用；停用后不能新发布，历史组队仍可查看'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='运动项目表';

-- ------------------------------------------------------------
-- 3. 组队表（team_info）
--    外键：发起人ID → 用户.用户ID（来自"发起"联系）
--          项目ID   → 运动项目.项目ID（来自"选用"联系）
-- ------------------------------------------------------------
CREATE TABLE team_info (
    组队ID       INT PRIMARY KEY AUTO_INCREMENT COMMENT '主键，组队唯一编号',
    发起人ID     INT NOT NULL COMMENT '外键→用户.用户ID；只有发起人能改/删/取消/审核',
    项目ID       INT NOT NULL COMMENT '外键→运动项目.项目ID',
    标题         VARCHAR(100) NOT NULL COMMENT '组队标题',
    详细说明     TEXT COMMENT '活动详情（玩法、集合方式、装备要求）',
    开始时间     DATETIME NOT NULL COMMENT '活动开始时间（冲突检测用）',
    结束时间     DATETIME NOT NULL COMMENT '活动结束时间（冲突检测用），必须晚于开始时间',
    活动地点     VARCHAR(200) NOT NULL COMMENT '活动地点（冲突检测用）；写入前统一 TRIM 并折叠空格',
    报名截止时间 DATETIME COMMENT '报名截止时间，留空表示不限；必须早于开始时间',
    需求人数     INT NOT NULL DEFAULT 4 COMMENT '想招募的人数，**不含发起人本人**',
    已通过人数   INT NOT NULL DEFAULT 0 COMMENT '审核通过（或自动通过）的报名人数，**不含发起人**',
    审核方式     ENUM('自动通过','发起人审核') DEFAULT '自动通过' COMMENT '报名是否需要发起人审核',
    公告内容     TEXT COMMENT '发起人公告，列表页与名单页都会展示',
    状态         ENUM('招募中','已满','已结束','已取消','已截止') DEFAULT '招募中' COMMENT '满员自动改已满；报名截止时间已过自动改已截止；活动结束自动改已结束；发起人可主动取消',
    运动水平     VARCHAR(50) COMMENT '新手/进阶/高手，空表示不限（应用层限定取值）',
    创建时间     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '时间戳：发布时间，由数据库生成，列表里显示',
    FOREIGN KEY (发起人ID) REFERENCES sys_user(用户ID) ON DELETE RESTRICT,
    FOREIGN KEY (项目ID)   REFERENCES sport_type(项目ID) ON DELETE RESTRICT,
    CHECK (结束时间 > 开始时间),
    CONSTRAINT chk_team_passed_nonnegative CHECK (已通过人数 >= 0),
    CHECK (已通过人数 <= 需求人数),
    CHECK (需求人数 >= 1),
    -- 冲突检测的查找路径：（状态, 地点）定位候选行，再比较时间区间
    INDEX idx_team_conflict (状态, 活动地点),
    -- 列表默认排序：招募中优先 + 开始时间升序；筛选常带 状态 / 项目ID
    INDEX idx_team_query (状态, 项目ID, 开始时间),
    INDEX idx_team_owner (发起人ID, 开始时间)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='组队信息表';

-- ------------------------------------------------------------
-- 4. 报名表（team_apply）—— 由 M:N 联系转出
--    主键：(用户ID, 组队ID)，同一用户同一组队只能报一次
--    时间戳：报名时间默认当前时间；审核时间在审核动作时写入
--    被拒绝的记录允许被"重置为待审核"以支持重新报名（不新增行，仍满足联合主键）
-- ------------------------------------------------------------
CREATE TABLE team_apply (
    用户ID     INT NOT NULL COMMENT '外键→用户.用户ID（联合主键）',
    组队ID     INT NOT NULL COMMENT '外键→组队.组队ID（联合主键）',
    报名时间   DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '时间戳：报名自动记录，由数据库生成',
    报名状态   ENUM('待审核','已通过','已拒绝') DEFAULT '待审核' COMMENT '审核状态',
    审核时间   DATETIME DEFAULT NULL COMMENT '时间戳：审核时写入 NOW()，未审核为空',
    审核备注   VARCHAR(200) COMMENT '审核说明，由发起人在审核弹窗中填写',
    报名留言   VARCHAR(200) COMMENT '报名时给发起人的话',
    是否已读   TINYINT DEFAULT 0 COMMENT '发起人是否已查看这条报名：0=未读 1=已读（名单页显示未读红点）',
    PRIMARY KEY (用户ID, 组队ID),
    -- 级联删除：删组队时报名记录自动清理，应用层不需要先删子表
    FOREIGN KEY (用户ID) REFERENCES sys_user(用户ID)  ON DELETE CASCADE,
    FOREIGN KEY (组队ID) REFERENCES team_info(组队ID) ON DELETE CASCADE,
    -- 名单按报名时间排序
    INDEX idx_apply_time (组队ID, 报名时间),
    INDEX idx_apply_user (用户ID, 报名状态)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='报名表';

-- ============================================================
-- 冲突检测触发器（老师要求的第 2 点）
-- 规则：同一活动地点 + 时间区间重叠的两条组队，不允许同时处于"非已取消"状态
-- 重叠判断：新开始 < 旧结束 AND 新结束 > 旧开始
--
-- 地点比较采用「规范化」形式：
--   先去掉首尾空白，再去掉中间所有半角空格与全角空格（　）后比较。
--   这样 "体育馆篮球场"、"体育馆 篮球场"、"体育馆　篮球场 " 会被判为同一地点，
--   堵住「改几个空格就绕过冲突检测」这个漏洞。
--
-- 局限（已写入《设计变更说明》，答辩要主动说）：
--   仍是文本比较，"体育馆篮球场" 与 "体育馆-篮球场"、
--   "体育馆羽毛球馆二馆" 与 "羽毛球馆二馆" 仍会被当成不同地点。
--   彻底解决需要抽 venue 场地表 + 外键，属于二期。
-- ============================================================
DELIMITER $$

-- ============================================================
-- 【状态由数据库自己算】
-- `状态` 不再由应用层"想起来才写"，而是在每次 INSERT/UPDATE 时由触发器按
-- 「取消标记 + 时间 + 人数」重算一遍。这样无论谁改数据（页面、SQL、Navicat），
-- 落库的 `状态` 都不可能和 `报名截止时间` / `结束时间` 打架。
-- 优先级：已取消（人工，保持）> 已结束（时间到）> 已截止（报名截止过）> 已满（人数满）> 招募中
-- ============================================================
CREATE TRIGGER trg_team_status_insert
BEFORE INSERT ON team_info
FOR EACH ROW
BEGIN
    IF NEW.状态 <> '已取消' THEN
        SET NEW.状态 = CASE
            WHEN NEW.结束时间 <= NOW() THEN '已结束'
            WHEN NEW.报名截止时间 IS NOT NULL AND NEW.报名截止时间 <= NOW() THEN '已截止'
            WHEN NEW.已通过人数 >= NEW.需求人数 THEN '已满'
            ELSE '招募中'
        END;
    END IF;
END$$

CREATE TRIGGER trg_team_status_update
BEFORE UPDATE ON team_info
FOR EACH ROW
BEGIN
    -- 「已取消」是人工动作，不会被时间冲掉；其余一律按最新数据重算
    IF NEW.状态 <> '已取消' THEN
        SET NEW.状态 = CASE
            WHEN NEW.结束时间 <= NOW() THEN '已结束'
            WHEN NEW.报名截止时间 IS NOT NULL AND NEW.报名截止时间 <= NOW() THEN '已截止'
            WHEN NEW.已通过人数 >= NEW.需求人数 THEN '已满'
            ELSE '招募中'
        END;
    END IF;
END$$

-- ============================================================
-- 冲突检测（同时间同地点不能有两场）
-- ============================================================
CREATE TRIGGER trg_team_conflict_insert
BEFORE INSERT ON team_info
FOR EACH ROW
BEGIN
    IF NEW.状态 <> '已取消' AND EXISTS (
        SELECT 1 FROM team_info t
        WHERE REPLACE(REPLACE(TRIM(t.活动地点), ' ', ''), '　', '')
            = REPLACE(REPLACE(TRIM(NEW.活动地点), ' ', ''), '　', '')
          AND t.状态 <> '已取消'
          AND NEW.开始时间 < t.结束时间
          AND NEW.结束时间 > t.开始时间
    ) THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '冲突检测失败：同一时间同一地点已有其他组队';
    END IF;
END$$

CREATE TRIGGER trg_team_conflict_update
BEFORE UPDATE ON team_info
FOR EACH ROW
BEGIN
    -- 只有「地点 / 开始 / 结束」变了，才需要重新查冲突。
    -- 状态是由上面的 trg_team_status_update 派生的，它变来变去不代表场地变了，
    -- 所以不再参与冲突判断（否则「已满 → 已截止」这种纯状态变化会误报冲突）。
    -- 唯一的例外：从「已取消」恢复，必须重新查一次——这期间场地可能已被别人占了。
    IF (
           REPLACE(REPLACE(TRIM(NEW.活动地点), ' ', ''), '　', '')
        <> REPLACE(REPLACE(TRIM(OLD.活动地点), ' ', ''), '　', '')
        OR NEW.开始时间 <> OLD.开始时间
        OR NEW.结束时间 <> OLD.结束时间
        OR (OLD.状态 = '已取消' AND NEW.状态 <> '已取消')
    ) THEN
        IF EXISTS (
            SELECT 1 FROM team_info t
            WHERE t.组队ID <> NEW.组队ID
              AND REPLACE(REPLACE(TRIM(t.活动地点), ' ', ''), '　', '')
                = REPLACE(REPLACE(TRIM(NEW.活动地点), ' ', ''), '　', '')
              AND t.状态 <> '已取消'
              AND NEW.开始时间 < t.结束时间
              AND NEW.结束时间 > t.开始时间
        ) THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '冲突检测失败：同一时间同一地点已有其他组队';
        END IF;
    END IF;
END$$


-- ============================================================
-- 个人时间冲突：同一个人同一时段只能有一场「已通过」
-- 应用层会在审批前先查并给出友好提示；这里是最后一道防线，
-- 防止两个发起人同时点「通过」时双双重置（check-then-act 竞态）。
-- 只看「已通过」：待审核只是意向，不该挡别人；已取消/已结束的组队也不算。
-- ============================================================
CREATE TRIGGER trg_apply_personal_conflict_insert
BEFORE INSERT ON team_apply
FOR EACH ROW
BEGIN
    IF NEW.报名状态 = '已通过' THEN
        IF EXISTS (
            SELECT 1 FROM team_apply b
            JOIN team_info bt ON bt.组队ID = b.组队ID
            JOIN team_info nt ON nt.组队ID = NEW.组队ID
            WHERE b.用户ID = NEW.用户ID
              AND b.组队ID <> NEW.组队ID
              AND b.报名状态 = '已通过'
              AND bt.状态 NOT IN ('已取消','已结束')
              AND nt.状态 NOT IN ('已取消','已结束')
              AND nt.开始时间 < bt.结束时间
              AND nt.结束时间 > bt.开始时间
        ) THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '时间冲突：同一个人同一时段只能参加一场活动';
        END IF;
    END IF;
END$$

CREATE TRIGGER trg_apply_personal_conflict_update
BEFORE UPDATE ON team_apply
FOR EACH ROW
BEGIN
    -- 只在「从非已通过变成已通过」时检查；撤销审核（已通过→待审核）不查
    IF NEW.报名状态 = '已通过' AND OLD.报名状态 <> '已通过' THEN
        IF EXISTS (
            SELECT 1 FROM team_apply b
            JOIN team_info bt ON bt.组队ID = b.组队ID
            JOIN team_info nt ON nt.组队ID = NEW.组队ID
            WHERE b.用户ID = NEW.用户ID
              AND b.组队ID <> NEW.组队ID
              AND b.报名状态 = '已通过'
              AND bt.状态 NOT IN ('已取消','已结束')
              AND nt.状态 NOT IN ('已取消','已结束')
              AND nt.开始时间 < bt.结束时间
              AND nt.结束时间 > bt.开始时间
        ) THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '时间冲突：同一个人同一时段只能参加一场活动';
        END IF;
    END IF;
END$$

DELIMITER ;

-- ============================================================
-- 定时事件：时间流逝也得让状态跟上
-- 触发器只能管"有人写"的时刻；如果没人动这条记录，报名截止时间照样会过去。
-- 所以再挂一个每秒/每分钟跑一次的 EVENT，把该变的自己改掉。
-- 需要 event_scheduler=ON（init_db.py 会尝试打开；关掉也不影响正确性，
-- 因为应用层还有一层兜底收尾）。
-- ============================================================
CREATE EVENT IF NOT EXISTS ev_team_status_refresh
ON SCHEDULE EVERY 1 MINUTE
COMMENT '按时间重算组队状态：已截止 / 已结束（数据库自己维护，不依赖应用）'
DO
    UPDATE team_info
       SET `状态` = CASE
             WHEN `结束时间` <= NOW() THEN '已结束'
             WHEN `报名截止时间` IS NOT NULL AND `报名截止时间` <= NOW() THEN '已截止'
             WHEN `已通过人数` >= `需求人数` THEN '已满'
             ELSE '招募中'
           END
     WHERE `状态` <> '已取消'
       AND `状态` <> CASE
             WHEN `结束时间` <= NOW() THEN '已结束'
             WHEN `报名截止时间` IS NOT NULL AND `报名截止时间` <= NOW() THEN '已截止'
             WHEN `已通过人数` >= `需求人数` THEN '已满'
             ELSE '招募中'
           END;

-- ============================================================
-- 满额自动改状态（老师要求的第 3 点）
-- 应用层逻辑（app.py 的 api_apply / api_review_apply）：
--   SELECT ... FOR UPDATE 锁住组队行
--   → 校验 已通过人数 < 需求人数（满了直接返回 409「名额已满」）
--   → 写报名记录（报名时间由 DEFAULT CURRENT_TIMESTAMP 生成）
--   → 已通过人数 + 1
--   → 若 已通过人数 >= 需求人数，同事务内把状态改为「已满」
-- 演示时可在 Navicat 里手动复现：
--   UPDATE team_apply SET 报名状态='已通过', 审核时间=NOW() WHERE 用户ID=2 AND 组队ID=1;
--   UPDATE team_info   SET 已通过人数=已通过人数+1 WHERE 组队ID=1;
--   UPDATE team_info   SET 状态='已满' WHERE 组队ID=1 AND 已通过人数>=需求人数;
-- ============================================================

-- ============================================================
-- 演示数据（可直接跑通：增 / 删 / 改 / 查）
-- ============================================================

-- 用户：1 个发起人 + 3 个报名者（密码哈希/盐值为演示占位值）
-- 说明：占位哈希无法登录，init_db.py 会把 4 个演示账号的密码统一改成 123456
INSERT INTO sys_user (用户名, 密码哈希, 盐值, 真实姓名, 性别, 手机号, 邮箱, 角色) VALUES
('demo1',   'a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2', 'salt001', '成员 A',   '女', '13800000001', 'user01@example.com',   '普通用户'),
('demo2', 'b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3', 'salt002', '成员 B', '女', '13800000002', 'user02@example.com', '普通用户'),
('demo3',   'c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4', 'salt003', '成员 C', '女', '13800000003', 'user03@example.com',   '普通用户'),
('demo4', 'd4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5', 'salt004', '成员 D', '男', '13800000004', 'user04@example.com', '普通用户');

-- 运动项目（字典表）
-- 说明：这是一张可扩展的字典表，加项目只要往这里插一行，不用改表结构、不用改代码。
-- 注意：前三条的顺序不要动 —— 自动化测试里用「项目ID=2」代表羽毛球。
INSERT INTO sport_type (运动名称, 项目简介, 启用状态) VALUES
('篮球',   '三人制/五人制篮球',   1),
('羽毛球', '单打/双打，场地需预订', 1),
('跑步',   '夜跑与晨跑，操场或公园', 1),
('足球',   '五人制/七人制足球',   1),
('游泳',   '需自带泳具，注意安全',  1),
('乒乓球', '单打/双打，室内为主',  1),
('网球',   '单打/双打，场地需预订', 1),
('排球',   '六人制/沙排',         1),
('骑行',   '公路或绿道骑行',      1),
('健身',   '健身房力量/有氧训练',  1);

-- 组队信息
-- 时间全部用「相对今天」的表达式：DATE_ADD(CURDATE(), INTERVAL n DAY)
-- 这样无论哪天初始化，演示数据都是「未来 1~3 天」的活动。
-- （第一版把日期写死成 12-05/12-06，装完就全是"已结束"，别人打开一个能报名的都看不到）
-- 需求人数 6 / 8 / 4 表示"还要找几个人"，不含发起人本人。
-- 三条的地点/时间互不重叠，不会触发冲突检测。
INSERT INTO team_info
(发起人ID, 项目ID, 标题, 详细说明, 开始时间, 结束时间, 活动地点, 报名截止时间, 需求人数, 已通过人数, 审核方式, 公告内容, 状态, 运动水平)
VALUES
(1, 1, '明天下午篮球 3v3', '体育馆篮球场，3v3，欢迎进阶选手',
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '14:00:00'),
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '16:00:00'),
 '体育馆篮球场·场地一',
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '12:00:00'),
 2, 0, '自动通过', '自带水，穿运动鞋', '招募中', '进阶'),
(1, 3, '后天夜跑 5 公里', '中心操场夜跑，配速 6:30，新手友好',
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 2 DAY), '19:00:00'),
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 2 DAY), '20:30:00'),
 '中心操场',
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL -1 DAY), '20:00:00'),
 8, 0, '发起人审核', '配速 6:30，量力而行', '已截止', '新手'),
(1, 2, '大后天羽毛球双打', '羽毛球馆 2 小时，双打为主，球拍自带',
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 3 DAY), '10:00:00'),
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 3 DAY), '12:00:00'),
 '羽毛球馆·场地三',
 TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 3 DAY), '09:00:00'),
 4, 0, '发起人审核', '提前 10 分钟到场热身', '招募中', '新手');

-- 报名记录（报名时间自动取当前时间，无需填写）
INSERT INTO team_apply (用户ID, 组队ID, 报名状态, 报名留言) VALUES
(2, 1, '已通过', '我来打前锋'),
(3, 1, '已通过', '可以帮你凑人数');

-- 同步已通过人数（演示数据是手工插入的，需要同步计数）
UPDATE team_info SET 已通过人数 = 2, 状态 = '已满' WHERE 组队ID = 1;

-- ============================================================
-- 验证冲突检测（现场演示用，故意插一条同时间同地点的组队）
-- 执行后会报 45000 错误，说明触发器生效
-- ============================================================
-- INSERT INTO team_info
-- (发起人ID, 项目ID, 标题, 详细说明, 开始时间, 结束时间, 活动地点, 需求人数, 状态)
-- VALUES
-- (2, 1, '冲突测试', '同一时间同一地点',
--  TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '15:00:00'),
--  TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '17:00:00'),
--  '体育馆篮球场·场地一', 6, '招募中');
-- 预期结果：ERROR 1644 (45000): 冲突检测失败：同一时间同一地点已有其他组队
--
-- 规范化验证（本版新增，演示时可加这一句"连加空格都绕不过去"）：
-- INSERT INTO team_info (发起人ID, 项目ID, 标题, 开始时间, 结束时间, 活动地点, 需求人数, 状态)
-- VALUES (2, 1, '空格绕过测试',
--         TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '15:00:00'),
--         TIMESTAMP(DATE_ADD(CURDATE(), INTERVAL 1 DAY), '17:00:00'),
--         ' 体育馆 篮球场·场地一 ', 6, '招募中');
-- 预期结果：同样报 45000（首尾空格与中间的半角空格已被规范化掉）

-- ============================================================
-- 演示主线（增删改查一条龙，照这个顺序点）
-- 增：发布组队
-- 改：修改组队 → 报名 → 已通过人数 +1 → 满额时状态改"已满"
-- 删：发起人删除组队（报名记录由外键 ON DELETE CASCADE 自动清理）
-- 查：组队广场列表 / 关键字查询 / 报名名单
-- ============================================================
