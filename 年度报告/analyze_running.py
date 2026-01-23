import csv
from datetime import datetime, timedelta
from collections import defaultdict

# 读取数据
records = []
with open('/Users/fujun/node/家庭记账/年度报告/2024-25年跑步记录-工作表1.csv', 'r', encoding='utf-8-sig') as f:
    reader = csv.DictReader(f)
    print("CSV 字段:", reader.fieldnames)
    for i, row in enumerate(reader):
        if row['距离'] and row['开始运动时间']:
            try:
                distance = float(row['距离'])
                date_str = row['开始运动时间']
                date = datetime.strptime(date_str, '%Y/%m/%d %H:%M:%S')
                
                # 解析配速
                pace_str = row['平均时速/配速'].replace('"', '').replace("'", ":")
                
                # 解析时长
                duration_str = row['运动时长']
                
                # 获取心率
                hr = row['平均心率']
                avg_hr = int(hr) if hr and hr != '-.-' else None
                
                # 获取跑力
                running_power = row['即时跑力']
                power = float(running_power) if running_power and running_power != '-.-' else None
                
                # 记录类型
                record_type = row['记录类型']
                
                records.append({
                    'date': date,
                    'distance': distance,
                    'duration': duration_str,
                    'pace': pace_str,
                    'avg_hr': avg_hr,
                    'power': power,
                    'type': record_type,
                    'name': row['名称'],
                    'year': date.year
                })
            except Exception as e:
                pass

# 按年份分组
by_year = defaultdict(list)
for r in records:
    by_year[r['year']].append(r)

# 基础统计
total_runs = len(records)
total_distance = sum(r['distance'] for r in records)

# 年度统计
year_stats = {}
for year in [2024, 2025]:
    year_records = by_year[year]
    if year_records:
        year_stats[year] = {
            'runs': len(year_records),
            'distance': sum(r['distance'] for r in year_records),
            'avg_per_run': sum(r['distance'] for r in year_records) / len(year_records),
        }

# 比赛记录
races = [r for r in records if r['type'] == '比赛记录']
half_marathons = [r for r in races if r['distance'] >= 21]
full_marathons = [r for r in races if r['distance'] >= 42]

# 月度统计
monthly_distance = defaultdict(float)
monthly_runs = defaultdict(int)
for r in records:
    key = f"{r['year']}-{r['date'].month:02d}"
    monthly_distance[key] += r['distance']
    monthly_runs[key] += 1

# 最长单次跑步
max_single_run = max(records, key=lambda x: x['distance'])

# 10公里以上的长距离跑
long_runs = [r for r in records if r['distance'] >= 10]

# 跑力进步 (取有效跑力值)
power_records = [(r['date'], r['power']) for r in records if r['power']
                 and r['distance'] >= 5]  # 只看5公里以上的跑力
if power_records:
    power_records.sort(key=lambda x: x[0])
    early_powers = [p[1] for p in power_records[:10]]  # 前10次
    recent_powers = [p[1] for p in power_records[-10:]]  # 最近10次
    early_avg = sum(early_powers) / len(early_powers) if early_powers else 0
    recent_avg = sum(recent_powers) / len(recent_powers) if recent_powers else 0

# 连续跑步天数计算
run_dates = sorted(set(r['date'].date() for r in records))
max_streak = 1
current_streak = 1
for i in range(1, len(run_dates)):
    if (run_dates[i] - run_dates[i-1]).days == 1:
        current_streak += 1
        max_streak = max(max_streak, current_streak)
    else:
        current_streak = 1

# 跑步时间段分析
time_periods = {'晨跑(5-9点)': 0, '上午(9-12点)': 0, '下午(12-18点)': 0, '夜跑(18-24点)': 0}
for r in records:
    hour = r['date'].hour
    if 5 <= hour < 9:
        time_periods['晨跑(5-9点)'] += 1
    elif 9 <= hour < 12:
        time_periods['上午(9-12点)'] += 1
    elif 12 <= hour < 18:
        time_periods['下午(12-18点)'] += 1
    else:
        time_periods['夜跑(18-24点)'] += 1

# 输出统计结果
print("=" * 60)
print("🏃 两年跑步总结 (2024-2025) 🏃")
print("=" * 60)

print(f"\n📊 【总体成绩】")
print(f"   累计跑步：{total_runs} 次")
print(f"   总里程：{total_distance:.2f} 公里")
print(f"   相当于绕地球 {total_distance/40075*100:.3f}%")

print(f"\n📅 【年度对比】")
for year in [2024, 2025]:
    if year in year_stats:
        s = year_stats[year]
        print(f"   {year}年：{s['runs']}次跑步，{s['distance']:.2f}公里，场均{s['avg_per_run']:.2f}km")

if 2024 in year_stats and 2025 in year_stats:
    dist_growth = year_stats[2025]['distance'] - year_stats[2024]['distance']
    runs_growth = year_stats[2025]['runs'] - year_stats[2024]['runs']
    print(f"   📈 2025年比2024年多跑了 {dist_growth:.2f}公里，多跑了 {runs_growth}次")

print(f"\n🏅 【比赛成绩】")
print(f"   完成比赛：{len(races)} 场")
print(f"   其中半程马拉松：{len(half_marathons)} 场")
print(f"   全程马拉松：{len(full_marathons)} 场")
print(f"\n   比赛列表：")
for r in sorted(races, key=lambda x: x['date']):
    dist_type = "全马" if r['distance'] >= 42 else "半马"
    print(f"   📍 {r['date'].strftime('%Y/%m/%d')} {r['name']} ({dist_type})")

print(f"\n💪 【跑力进步】")
print(f"   初期平均跑力：{early_avg:.1f}")
print(f"   近期平均跑力：{recent_avg:.1f}")
print(f"   跑力提升：{recent_avg - early_avg:.1f} ⬆️")

print(f"\n🌙 【跑步时段】")
for period, count in sorted(time_periods.items(), key=lambda x: -x[1]):
    bar = "█" * int(count / total_runs * 30)
    print(f"   {period}：{count}次 ({count/total_runs*100:.1f}%) {bar}")

print(f"\n🔥 【长距离跑】(≥10km)")
print(f"   完成次数：{len(long_runs)} 次")
print(f"   占总跑步的 {len(long_runs)/total_runs*100:.1f}%")

print(f"\n📈 【最佳纪录】")
print(f"   单次最长距离：{max_single_run['distance']:.2f}公里 ({max_single_run['name']})")
print(f"   最长连续跑步天数：{max_streak} 天")

# 找月度最高
best_month = max(monthly_distance.items(), key=lambda x: x[1])
print(f"   月度最高里程：{best_month[0]} - {best_month[1]:.2f}公里")

print(f"\n🎊 【坚持的力量】")
print(f"   活跃月份：{len(monthly_distance)} 个月")
avg_monthly = total_distance / len(monthly_distance)
print(f"   月均跑量：{avg_monthly:.2f}公里")

# 计算跑步天数
run_days = len(run_dates)
first_day = min(run_dates)
last_day = max(run_dates)
total_days = (last_day - first_day).days + 1
print(f"   跑步天数：{run_days}天 / 总共{total_days}天 ({run_days/total_days*100:.1f}%)")

print("\n" + "=" * 60)
print("✨ 两年坚持，从新手到跑者的蜕变！")
print("   每一步都算数，每一滴汗都值得！")
print("=" * 60)
