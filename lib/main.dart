import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

void main() => runApp(const JobRadar());

class JobRadar extends StatelessWidget {
  const JobRadar({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'JobRadar USA',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorSchemeSeed: const Color(0xFF00897B),
        useMaterial3: true,
      ),
      home: const RadarHome(),
    );
  }
}

class RadarHome extends StatefulWidget {
  const RadarHome({super.key});

  @override
  State<RadarHome> createState() => _RadarHomeState();
}

class _RadarHomeState extends State<RadarHome> {
  int selected = 0;
  final roles = [
    'Database Administrator',
    'MySQL DBA',
    'MariaDB',
    'PostgreSQL DBA',
    'Database Engineer',
    'Database Support Engineer',
    'SQL Developer',
    'ETL Developer',
    'Data Analyst',
    'Business Intelligence Analyst',
    'Business Systems Analyst',
    'Linux Administrator',
  ];

  Future<void> search(String role) async {
    final url = Uri.https(
      'www.indeed.com',
      '/jobs',
      {
        'q': role,
        'l': 'United States',
        'fromage': '3',
        'jt': 'fulltime',
      },
    );
    if (!await launchUrl(
      url,
      mode: LaunchMode.externalApplication,
    )) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Unable to open search')),
        );
      }
    }
  }

  Widget dashboard() {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        const Text(
          'Your nationwide job radar',
          style: TextStyle(
            fontSize: 26,
            fontWeight: FontWeight.bold,
          ),
        ),
        const SizedBox(height: 16),
        const Card(
          child: ListTile(
            leading: Icon(Icons.public),
            title: Text('50 States + DC'),
            subtitle: Text('Nationwide search scope'),
          ),
        ),
        const Card(
          child: ListTile(
            leading: Icon(Icons.work_outline),
            title: Text('0–3 years'),
            subtitle: Text('Target experience requirements'),
          ),
        ),
        const Card(
          child: ListTile(
            leading: Icon(Icons.security),
            title: Text('H-1B eligibility'),
            subtitle: Text('Manual verification required'),
          ),
        ),
        const SizedBox(height: 16),
        FilledButton.icon(
          onPressed: () => setState(() => selected = 1),
          icon: const Icon(Icons.search),
          label: const Text('Find jobs'),
        ),
      ],
    );
  }

  Widget searches() {
    return ListView.builder(
      padding: const EdgeInsets.all(12),
      itemCount: roles.length,
      itemBuilder: (context, index) {
        return Card(
          child: ListTile(
            leading: const Icon(Icons.work_outline),
            title: Text(roles[index]),
            subtitle: const Text('Indeed • Last 3 days'),
            trailing: const Icon(Icons.open_in_new),
            onTap: () => search(roles[index]),
          ),
        );
      },
    );
  }

  Widget alerts() {
    return const Center(
      child: Padding(
        padding: EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.notifications_none, size: 64),
            SizedBox(height: 16),
            Text(
              'Job alerts',
              style: TextStyle(fontSize: 24),
            ),
            SizedBox(height: 12),
            Text(
              'Automatic alerts require the monitoring '
              'server to be connected.',
              textAlign: TextAlign.center,
            ),
          ],
        ),
      ),
    );
  }

  Widget profile() {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: const [
        Text(
          'Candidate profile',
          style: TextStyle(
            fontSize: 24,
            fontWeight: FontWeight.bold,
          ),
        ),
        ListTile(
          title: Text('Education'),
          subtitle: Text('MS Information Systems'),
        ),
        ListTile(
          title: Text('Experience'),
          subtitle: Text('19 months — DBA and System Admin'),
        ),
        ListTile(
          title: Text('Technical skills'),
          subtitle: Text(
            'MySQL, MariaDB, PostgreSQL, SQL, Linux, '
            'Python, Power BI, RBAC, migrations, '
            'backup and recovery',
          ),
        ),
        ListTile(
          title: Text('Target experience'),
          subtitle: Text('0–3 years'),
        ),
        ListTile(
          title: Text('Required screening'),
          subtitle: Text(
            'Exclude citizenship, green card, clearance '
            'and explicit no-sponsorship requirements.',
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final pages = [
      dashboard(),
      searches(),
      alerts(),
      profile(),
    ];

    return Scaffold(
      appBar: AppBar(
        leading: const Icon(Icons.radar),
        title: const Text('JobRadar USA'),
      ),
      body: pages[selected],
      bottomNavigationBar: NavigationBar(
        selectedIndex: selected,
        onDestinationSelected: (value) {
          setState(() => selected = value);
        },
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.home_outlined),
            label: 'Home',
          ),
          NavigationDestination(
            icon: Icon(Icons.search),
            label: 'Jobs',
          ),
          NavigationDestination(
            icon: Icon(Icons.notifications_outlined),
            label: 'Alerts',
          ),
          NavigationDestination(
            icon: Icon(Icons.person_outline),
            label: 'Profile',
          ),
        ],
      ),
    );
  }
}
